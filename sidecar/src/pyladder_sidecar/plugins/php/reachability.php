<?php
/*
 * Static reachability for construct checks: `Pyladder::uses(..., live: true)`.
 *
 * A presence-only construct check is satisfied by a construct that never runs
 * (reviews B15 258, 263, 271; B16 273, 274, 283). With `live: true` a check
 * only sees nodes this analysis marks LIVE. It is a static approximation over
 * php-parser's tree, never an execution trace. A node is DEAD when it sits:
 *
 *   1. in a branch whose condition is a constant: `if (false)`, the `else` of
 *      `if (true)`, `while (false)`, a `for` whose condition is false, the
 *      unchosen arm of a constant ternary, the right side of `false && ...`
 *      or `true || ...` (constants: literals, true/false/null, and what
 *      php-parser's ConstExprEvaluator folds from them);
 *   2. after a statement that always leaves its block: return, throw, exit,
 *      break, continue, or an if/else or try whose every branch does;
 *   3. in a function (declared or a closure stored in a variable) that no live
 *      code calls. The roots are the top-level statements and every function
 *      the checks or setup call by name (`{name}(...)`: they are what runs it);
 *      a call is a call by name, or the name as a string anywhere live (a
 *      string callable such as 'to_number');
 *   4. in a statement whose value is thrown away and that has no effect: an
 *      assignment to a local variable nothing reads (`$unused = ...`), a call
 *      to a side-effect-free builtin (`iterator_to_array(...);`,
 *      `memory_get_usage();`), a call to a user function that returns a value
 *      or is a generator, called with constants only (`to_number('1');`,
 *      `total(0, 0);`), or a pure expression (`$a === $b;`);
 *   5. in a `foreach` with an empty body over a plain variable, or by
 *      reference: it does nothing (`foreach ($tasks as &$t) {}`);
 *   6. in a user function whose only calls pass nothing but constants
 *      (`chain_all([], [])`, `total(0, 0)`): such a call cannot depend on the
 *      input, so it does not make the function's body live.
 *
 * Known limits, all on the side of calling code live:
 *   - every method of a live class is live (interfaces such as
 *     IteratorAggregate and ArrayAccess call methods PHP never names);
 *   - a reachable call whose only purpose is to satisfy a check (`total(0, 0);`
 *     whose result is used) is live: reachability is not data flow;
 *   - a condition that is false only at run time (`if ($n < 0)` with n >= 0)
 *     is live;
 *   - variables read through `compact`, `extract`, `$$`, `get_defined_vars`,
 *     `eval` or `include` make every assignment in that scope live; at the top
 *     level, a variable the checks mention is read;
 *   - a discarded call to a user function with no declared return type and no
 *     `return <value>` is live (it may print or write a global); one declared
 *     outside the source (setup, a `run_spec.files` file) is judged by its
 *     reflected return type, so only inside the runner.
 */

use PhpParser\ConstExprEvaluator;
use PhpParser\Node;
use PhpParser\Node\Expr;
use PhpParser\Node\Scalar;
use PhpParser\Node\Stmt;

final class PyladderLiveness
{
    /** Builtins with no effect beyond their result: a discarded call to one is dead. */
    private const PURE_PREFIXES = ['array_', 'str', 'mb_', 'ctype_', 'is_', 'json_', 'iterator_', 'preg_', 'substr', 'ucfirst', 'lcfirst', 'ucwords'];
    private const PURE = [
        'count', 'sizeof', 'in_array', 'implode', 'join', 'explode', 'sprintf', 'vsprintf', 'intdiv', 'abs', 'max',
        'min', 'round', 'floor', 'ceil', 'range', 'trim', 'ltrim', 'rtrim', 'memory_get_usage',
        'memory_get_peak_usage', 'number_format', 'gettype', 'get_debug_type', 'intval', 'floatval', 'strval',
        'boolval', 'sqrt', 'pow', 'fdiv', 'fmod', 'md5', 'sha1', 'crc32', 'hash', 'base64_encode',
        'base64_decode', 'serialize', 'date', 'strtotime', 'mktime', 'time', 'microtime', 'hrtime',
        'nl2br', 'htmlspecialchars', 'html_entity_decode', 'htmlentities', 'chr', 'ord', 'dechex', 'hexdec',
        'bin2hex', 'decbin', 'bindec', 'octdec', 'decoct', 'compact', 'func_get_args', 'func_num_args',
        'get_class', 'get_parent_class', 'get_object_vars', 'method_exists', 'property_exists',
        'class_exists', 'function_exists', 'iterator_to_array', 'iterator_count', 'spl_object_id',
        'spl_object_hash', 'array_key_first', 'array_key_last', 'key_exists', 'uniqid', 'lcg_value',
    ];
    /** Functions whose presence means variables are read by name. */
    private const DYNAMIC = ['compact', 'extract', 'get_defined_vars', 'eval', 'parse_str'];

    private SplObjectStorage $live;
    /** @var array<string, list<Stmt\Function_>> */
    private array $functions = [];
    /** @var array<string, true> */
    private array $called = [];
    private SplObjectStorage $scanned;
    private SplObjectStorage $readCounts;
    private ConstExprEvaluator $evaluator;
    private stdClass $topLevel;
    private string $context;
    /** @var list<Node> */
    private array $ast;

    /** The live nodes of `$ast`; `$context` is the checks' and setup's text. */
    public static function of(array $ast, string $context): SplObjectStorage
    {
        $analysis = new self($ast, $context);
        $analysis->run();
        return $analysis->live;
    }

    private function __construct(array $ast, string $context)
    {
        $this->ast = $ast;
        $this->context = $context;
        $this->live = new SplObjectStorage();
        $this->scanned = new SplObjectStorage();
        $this->readCounts = new SplObjectStorage();
        $this->topLevel = new stdClass();
        $this->evaluator = new ConstExprEvaluator(static function (): never {
            throw new PhpParser\ConstExprEvaluationException('not constant');
        });
    }

    private function run(): void
    {
        $this->hoist($this->ast);
        foreach ($this->functions as $name => $declared) {
            if (preg_match('/(?<![\w$\\\\>:])' . preg_quote($name, '/') . '\s*\(/i', $this->context)) {
                $this->called[$name] = true;
            }
        }
        $this->block($this->ast, null);
        do {
            $progress = false;
            foreach (array_keys($this->called) as $name) {
                foreach ($this->functions[$name] ?? [] as $function) {
                    if (!isset($this->scanned[$function])) {
                        $this->scanned[$function] = true;
                        $this->mark($function, false);
                        foreach ($function->params as $param) {
                            $this->walk($param);
                        }
                        $this->walk($function->returnType);
                        $this->walk($function->attrGroups);
                        $this->block($function->stmts, $function);
                        $progress = true;
                    }
                }
            }
        } while ($progress);
    }

    /** Unconditional declarations at the top level (or in a namespace) exist before any code runs. */
    private function hoist(array $stmts): void
    {
        foreach ($stmts as $stmt) {
            if ($stmt instanceof Stmt\Namespace_) {
                $this->hoist($stmt->stmts);
            } elseif ($stmt instanceof Stmt\Function_) {
                $this->functions[$stmt->name->toLowerString()][] = $stmt;
            }
        }
    }

    private function mark(?Node $node, bool $deep = true): void
    {
        if ($node === null) {
            return;
        }
        $this->live[$node] = true;
        if ($deep) {
            foreach ($node->getSubNodeNames() as $name) {
                $this->walk($node->$name);
            }
        }
    }

    /** @return bool whether the block always leaves (return, throw, exit, break, continue). */
    private function block(?array $stmts, ?Node $scope): bool
    {
        $left = false;
        foreach ($stmts ?? [] as $stmt) {
            if ($stmt instanceof Stmt\Function_) {
                $name = $stmt->name->toLowerString();
                if (!$left && !in_array($stmt, $this->functions[$name] ?? [], true)) {
                    $this->functions[$name][] = $stmt; // a conditional declaration, met live
                }
                continue;
            }
            if ($left && !$this->isClassLike($stmt) && !$stmt instanceof Stmt\Namespace_) {
                continue;
            }
            $left = $this->statement($stmt, $scope) || $left;
        }
        return $left;
    }

    private function isClassLike(Node $node): bool
    {
        return $node instanceof Stmt\ClassLike;
    }

    private function statement(Node $stmt, ?Node $scope): bool
    {
        if ($stmt instanceof Stmt\Return_ || $stmt instanceof Stmt\Break_ || $stmt instanceof Stmt\Continue_) {
            $this->mark($stmt);
            return true;
        }
        if ($stmt instanceof Stmt\Expression) {
            if ($stmt->expr instanceof Expr\Throw_ || $stmt->expr instanceof Expr\Exit_) {
                $this->mark($stmt);
                return true;
            }
            if ($this->discarded($stmt->expr, $scope)) {
                return false;
            }
            $this->live[$stmt] = true;
            $this->walk($stmt->expr, $scope);
            return false;
        }
        if ($stmt instanceof Stmt\Namespace_) {
            $this->live[$stmt] = true;
            $this->walk($stmt->name);
            return $this->block($stmt->stmts, $scope);
        }
        if ($stmt instanceof Stmt\Block) {
            $this->live[$stmt] = true;
            return $this->block($stmt->stmts, $scope);
        }
        if ($stmt instanceof Stmt\If_) {
            return $this->ifChain($stmt, $scope);
        }
        if ($stmt instanceof Stmt\While_) {
            $this->live[$stmt] = true;
            $this->walk($stmt->cond, $scope);
            if ($this->constant($stmt->cond, $truthy) && !$truthy) {
                return false;
            }
            $this->block($stmt->stmts, $scope);
            return false;
        }
        if ($stmt instanceof Stmt\Do_) {
            $this->live[$stmt] = true;
            $left = $this->block($stmt->stmts, $scope);
            $this->walk($stmt->cond, $scope);
            return $left;
        }
        if ($stmt instanceof Stmt\For_) {
            $this->live[$stmt] = true;
            $this->walk($stmt->init, $scope);
            $this->walk($stmt->cond, $scope);
            $last = $stmt->cond === [] ? null : $stmt->cond[count($stmt->cond) - 1];
            if ($last !== null && $this->constant($last, $truthy) && !$truthy) {
                return false;
            }
            $this->walk($stmt->loop, $scope);
            $this->block($stmt->stmts, $scope);
            return false;
        }
        if ($stmt instanceof Stmt\Foreach_) {
            $idle = $stmt->stmts === [] && ($stmt->byRef || $stmt->expr instanceof Expr\Variable);
            if ($idle) {
                return false;
            }
            $this->live[$stmt] = true;
            $this->walk($stmt->expr, $scope);
            $this->walk($stmt->keyVar, $scope);
            $this->walk($stmt->valueVar, $scope);
            $this->block($stmt->stmts, $scope);
            return false;
        }
        if ($stmt instanceof Stmt\Switch_) {
            $this->live[$stmt] = true;
            $this->walk($stmt->cond, $scope);
            foreach ($stmt->cases as $case) {
                $this->live[$case] = true;
                $this->walk($case->cond, $scope);
                $this->block($case->stmts, $scope);
            }
            return false;
        }
        if ($stmt instanceof Stmt\TryCatch) {
            $this->live[$stmt] = true;
            $left = $this->block($stmt->stmts, $scope);
            foreach ($stmt->catches as $catch) {
                $this->live[$catch] = true;
                $this->walk($catch->types);
                $this->walk($catch->var, $scope);
                $left = $this->block($catch->stmts, $scope) && $left;
            }
            if ($stmt->finally !== null) {
                $this->live[$stmt->finally] = true;
                $left = $this->block($stmt->finally->stmts, $scope) || $left;
            }
            return $left;
        }
        if ($stmt instanceof Stmt\ClassLike) {
            $this->classLike($stmt);
            return false;
        }
        $this->mark($stmt);
        return false;
    }

    private function ifChain(Stmt\If_ $if, ?Node $scope): bool
    {
        $this->live[$if] = true;
        $branches = [[$if->cond, $if->stmts, null]];
        foreach ($if->elseifs as $elseif) {
            $branches[] = [$elseif->cond, $elseif->stmts, $elseif];
        }
        $allLeave = true;
        foreach ($branches as [$cond, $stmts, $node]) {
            if ($node !== null) {
                $this->live[$node] = true;
            }
            $this->walk($cond, $scope);
            $known = $this->constant($cond, $truthy);
            if ($known && !$truthy) {
                continue; // this branch never runs
            }
            $allLeave = $this->block($stmts, $scope) && $allLeave;
            if ($known && $truthy) {
                return $allLeave; // nothing after a branch that always runs
            }
        }
        if ($if->else !== null) {
            $this->live[$if->else] = true;
            return $this->block($if->else->stmts, $scope) && $allLeave;
        }
        return false; // with no else, the if can fall through
    }

    private function classLike(Stmt\ClassLike $class): void
    {
        $this->live[$class] = true;
        foreach ($class->getSubNodeNames() as $name) {
            if ($name !== 'stmts') {
                $this->walk($class->$name);
            }
        }
        foreach ($class->stmts as $member) {
            if ($member instanceof Stmt\ClassMethod) {
                $this->live[$member] = true;
                foreach ($member->getSubNodeNames() as $name) {
                    if ($name !== 'stmts') {
                        $this->walk($member->$name);
                    }
                }
                $this->block($member->stmts, $member);
            } else {
                $this->mark($member);
            }
        }
    }

    /** Walk an expression (or anything not a statement list), marking it live. */
    private function walk(mixed $node, ?Node $scope = null): void
    {
        if (is_array($node)) {
            foreach ($node as $item) {
                $this->walk($item, $scope);
            }
            return;
        }
        if (!$node instanceof Node) {
            return;
        }
        if ($node instanceof Stmt\ClassLike) {
            $this->classLike($node);
            return;
        }
        if ($node instanceof Expr\Closure) {
            $this->live[$node] = true;
            $this->walk($node->params, $node);
            $this->walk($node->uses, $scope);
            $this->walk($node->returnType);
            $this->walk($node->attrGroups);
            $this->block($node->stmts, $node);
            return;
        }
        if ($node instanceof Expr\Ternary && $this->constant($node->cond, $truthy)) {
            $this->live[$node] = true;
            $this->walk($node->cond, $scope);
            $this->walk($truthy ? ($node->if ?? $node->cond) : $node->else, $scope);
            return;
        }
        if (($node instanceof Expr\BinaryOp\BooleanAnd || $node instanceof Expr\BinaryOp\LogicalAnd)
            && $this->constant($node->left, $truthy) && !$truthy) {
            $this->live[$node] = true;
            $this->walk($node->left, $scope);
            return;
        }
        if (($node instanceof Expr\BinaryOp\BooleanOr || $node instanceof Expr\BinaryOp\LogicalOr)
            && $this->constant($node->left, $truthy) && $truthy) {
            $this->live[$node] = true;
            $this->walk($node->left, $scope);
            return;
        }
        if ($node instanceof Expr\FuncCall && $node->name instanceof Node\Name && !$this->inert($node)) {
            $this->called[strtolower($node->name->getLast())] = true;
        }
        if ($node instanceof Scalar\String_ && preg_match('/^\\\\?[A-Za-z_][\w\\\\]*$/', $node->value)) {
            $parts = explode('\\', $node->value);
            $this->called[strtolower(end($parts))] = true;
        }
        $this->live[$node] = true;
        foreach ($node->getSubNodeNames() as $name) {
            $this->walk($node->$name, $scope);
        }
    }

    /** A call to a user function with only constant arguments (rule 6). */
    private function inert(Expr\FuncCall $call): bool
    {
        if (!isset($this->functions[strtolower($call->name->getLast())]) || $call->isFirstClassCallable()) {
            return false;
        }
        $args = $call->getArgs();
        if ($args === []) {
            return false;
        }
        foreach ($args as $arg) {
            if ($arg->unpack || !$this->constant($arg->value, $ignored)) {
                return false;
            }
        }
        return true;
    }

    private function constant(Node $expr, ?bool &$truthy): bool
    {
        if (!$expr instanceof Expr) {
            return false;
        }
        try {
            $truthy = (bool) $this->evaluator->evaluateDirectly($expr);
            return true;
        } catch (Throwable) {
            return false;
        }
    }

    /** Is this statement's expression a thrown-away value with no effect (rule 4)? */
    private function discarded(Expr $expr, ?Node $scope): bool
    {
        if ($expr instanceof Expr\Assign && $expr->var instanceof Expr\Variable && is_string($expr->var->name)) {
            return $this->pure($expr->expr) && !$this->isRead($expr->var->name, $scope);
        }
        if ($expr instanceof Expr\FuncCall && $expr->name instanceof Node\Name) {
            $name = strtolower($expr->name->getLast());
            if (isset($this->functions[$name])) {
                foreach ($this->functions[$name] as $function) {
                    if (!$this->returnsValue($function)) {
                        return false;
                    }
                }
                return $this->argsConstant($expr);
            }
            $defined = $this->definedElsewhere($name);
            if ($defined !== null) {
                return $this->returnsValueByType($defined) && $this->argsConstant($expr);
            }
            return $this->pureBuiltin($name) && $this->argsPure($expr);
        }
        return $this->pure($expr);
    }

    /**
     * At least one argument, and only constants: a user function given a
     * variable may change the object it holds (`checkout($items, $logger);`),
     * so only a call that cannot touch the input counts as thrown away.
     */
    private function argsConstant(Expr\FuncCall $call): bool
    {
        $args = $call->getRawArgs();
        if ($args === []) {
            return false;
        }
        foreach ($args as $arg) {
            if (!$arg instanceof Node\Arg || $arg->unpack || !$this->constant($arg->value, $ignored)) {
                return false;
            }
        }
        return true;
    }

    private function argsPure(Expr\FuncCall $call): bool
    {
        foreach ($call->getRawArgs() as $arg) {
            if ($arg instanceof Node\Arg && !$this->pure($arg->value)) {
                return false;
            }
        }
        return true;
    }

    private function pureBuiltin(string $name): bool
    {
        if (in_array($name, self::PURE, true)) {
            return true;
        }
        if (!function_exists($name) || !(new ReflectionFunction($name))->isInternal()) {
            return false;
        }
        foreach ((new ReflectionFunction($name))->getParameters() as $parameter) {
            if ($parameter->isPassedByReference()) {
                return false;
            }
        }
        foreach (self::PURE_PREFIXES as $prefix) {
            if (str_starts_with($name, $prefix)) {
                return true;
            }
        }
        return false;
    }

    /**
     * A user function the source calls but does not declare (from setup or a
     * `run_spec.files` file, in the runner's process), matched by its last
     * name segment; null when none is defined.
     */
    private function definedElsewhere(string $name): ?ReflectionFunction
    {
        foreach (get_defined_functions()['user'] as $function) {
            $parts = explode('\\', $function);
            if (strtolower(end($parts)) === $name) {
                return new ReflectionFunction($function);
            }
        }
        return null;
    }

    private function returnsValueByType(ReflectionFunction $function): bool
    {
        $type = $function->getReturnType();
        if ($type === null) {
            return $function->isGenerator();
        }
        return !in_array(strtolower((string) $type), ['void', 'never', 'null'], true);
    }

    private function returnsValue(Stmt\Function_ $function): bool
    {
        $type = $function->returnType;
        if ($type instanceof Node\Identifier && in_array($type->toLowerString(), ['void', 'never', 'null'], true)) {
            return false;
        }
        if ($type !== null) {
            return true;
        }
        $finder = new PhpParser\NodeFinder();
        return $finder->findFirst($function->stmts, static fn (Node $n): bool =>
            $n instanceof Expr\Yield_ || $n instanceof Expr\YieldFrom
            || ($n instanceof Stmt\Return_ && $n->expr !== null)) !== null;
    }

    /** No call (except a pure builtin), no write, no throw: evaluating it changes nothing. */
    private function pure(Node $expr): bool
    {
        $finder = new PhpParser\NodeFinder();
        $impure = $finder->findFirst([$expr], function (Node $n): bool {
            if ($n instanceof Expr\Closure || $n instanceof Expr\ArrowFunction) {
                return false; // defining a function runs nothing
            }
            if ($n instanceof Expr\FuncCall) {
                return !($n->name instanceof Node\Name) || isset($this->functions[strtolower($n->name->getLast())])
                    || !$this->pureBuiltin(strtolower($n->name->getLast()));
            }
            return $n instanceof Expr\MethodCall || $n instanceof Expr\NullsafeMethodCall
                || $n instanceof Expr\StaticCall || $n instanceof Expr\New_ || $n instanceof Expr\Assign
                || $n instanceof Expr\AssignOp || $n instanceof Expr\AssignRef || $n instanceof Expr\PreInc
                || $n instanceof Expr\PreDec || $n instanceof Expr\PostInc || $n instanceof Expr\PostDec
                || $n instanceof Expr\Include_ || $n instanceof Expr\Eval_ || $n instanceof Expr\Exit_
                || $n instanceof Expr\Print_ || $n instanceof Expr\Throw_ || $n instanceof Expr\Yield_
                || $n instanceof Expr\YieldFrom || $n instanceof Expr\ShellExec
                || $n instanceof Expr\ArrayDimFetch || $n instanceof Expr\ErrorSuppress;
        });
        return $impure === null;
    }

    /** Does anything read `$name` in `$scope` (null: the top level)? */
    private function isRead(string $name, ?Node $scope): bool
    {
        if ($name === 'this') {
            return true;
        }
        $key = $scope ?? $this->topLevel;
        if (!$this->readCounts->offsetExists($key)) {
            $this->readCounts[$key] = $this->reads($scope);
        }
        $reads = $this->readCounts[$key];
        if ($reads === null) {
            return true; // the scope reads variables by name
        }
        if ($scope === null && preg_match('/\$' . preg_quote($name, '/') . '(?!\w)/', $this->context)) {
            return true;
        }
        return ($reads[$name] ?? 0) > 0;
    }

    /** Reads per variable name in `$scope`; null when the scope reads names dynamically. */
    private function reads(?Node $scope): ?array
    {
        $body = $scope === null ? $this->ast : ($scope instanceof Expr\ArrowFunction ? [$scope->expr] : ($scope->stmts ?? []));
        $reads = [];
        $writes = new SplObjectStorage();
        $dynamic = false;
        $visit = function (mixed $node) use (&$visit, &$reads, $writes, &$dynamic, $scope): void {
            if (is_array($node)) {
                foreach ($node as $item) {
                    $visit($item);
                }
                return;
            }
            if (!$node instanceof Node) {
                return;
            }
            if ($node instanceof Stmt\Function_ || $node instanceof Stmt\ClassLike) {
                return; // their own scope
            }
            if ($node instanceof Expr\Closure) {
                $visit($node->uses); // only what it captures
                return;
            }
            if ($node instanceof Expr\Assign && $node->var instanceof Expr\Variable) {
                $writes[$node->var] = true;
            }
            if ($node instanceof Expr\Variable) {
                if (!is_string($node->name)) {
                    $dynamic = true;
                } elseif ($node->name === 'GLOBALS') {
                    $dynamic = $scope === null ? true : $dynamic;
                } elseif (!isset($writes[$node])) {
                    $reads[$node->name] = ($reads[$node->name] ?? 0) + 1;
                }
            }
            if ($node instanceof Stmt\Global_ || $node instanceof Stmt\Static_) {
                foreach ($node instanceof Stmt\Global_ ? $node->vars : $node->vars as $var) {
                    $target = $var instanceof Expr\Variable ? $var : ($var->var ?? null);
                    if ($target instanceof Expr\Variable && is_string($target->name)) {
                        $reads[$target->name] = ($reads[$target->name] ?? 0) + 1;
                    }
                }
            }
            if ($node instanceof Expr\Include_ || $node instanceof Expr\Eval_
                || ($node instanceof Expr\FuncCall && $node->name instanceof Node\Name
                    && in_array(strtolower($node->name->getLast()), self::DYNAMIC, true))) {
                $dynamic = true;
            }
            if ($node instanceof Expr\Assign) {
                $visit($node->expr); // the target is a write, visited after
                $visit($node->var);
                return;
            }
            foreach ($node->getSubNodeNames() as $name) {
                $visit($node->$name);
            }
        };
        $visit($body);
        if ($scope instanceof Stmt\Function_ || $scope instanceof Stmt\ClassMethod || $scope instanceof Expr\Closure) {
            foreach ($scope->params as $param) {
                if ($param->byRef && $param->var instanceof Expr\Variable && is_string($param->var->name)) {
                    $reads[$param->var->name] = ($reads[$param->var->name] ?? 0) + 1; // the caller sees it
                }
            }
            if ($scope instanceof Expr\Closure) {
                foreach ($scope->uses as $use) {
                    if ($use->byRef && is_string($use->var->name)) {
                        $reads[$use->var->name] = ($reads[$use->var->name] ?? 0) + 1;
                    }
                }
            }
        }
        return $dynamic ? null : $reads;
    }
}
