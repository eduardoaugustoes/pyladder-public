<?php
/*
 * The curriculum audit's view of PHP code (tools/quality_audit.py), through
 * the same vendored php-parser runner.php uses. Never part of grading.
 *
 *     php -n audit_ast.php < {"mode": "features"|"mutants", "items": [{"id", "source", ...}]}
 *
 * features: per item, the constructs it uses, as feature strings, or `error`
 * when php-parser refuses it. An `assert(...)` statement is skipped whole: it
 * is the scaffold a concept's code block checks its own claim with.
 *
 *     node:Expr_Match           a php-parser node kind (trivial glue is skipped)
 *     fn:str_contains           an internal function called by name
 *     class:ArrayObject         an internal class, interface or enum named in code
 *     const:PHP_INT_MAX         an internal constant
 *     type:static               a built-in type in a declaration
 *     mod:readonly              a modifier (readonly, abstract, final, static, private(set) ...)
 *     syntax:named-arg          a form with no node kind of its own (see SYNTAX below)
 *     phpunit:assertCount       a TestCase method a test calls on $this
 *
 * mutants: per item, behaviour-preserving rewrites of the source that remove
 * one construct each (the "construct-free" cheats), as
 * {"rewrite": name, "source": printed code}. Only rewrites listed in the
 * item's `rewrites` are tried; see REWRITES.
 */

spl_autoload_register(static function (string $class): void {
    if (str_starts_with($class, 'PhpParser\\')) {
        $file = __DIR__ . '/vendor/nikic/php-parser/lib/' . str_replace('\\', '/', $class) . '.php';
        if (is_file($file)) {
            require $file;
        }
    }
});

use PhpParser\Node;
use PhpParser\Node\Expr;
use PhpParser\Node\Name;
use PhpParser\Node\Scalar;
use PhpParser\Node\Stmt;
use PhpParser\NodeTraverser;
use PhpParser\NodeVisitor\NameResolver;
use PhpParser\NodeVisitorAbstract;
use PhpParser\ParserFactory;
use PhpParser\PrettyPrinter\Standard;

/** Node kinds that are glue, never a lesson of their own. */
const TRIVIAL = [
    'Name', 'Name_FullyQualified', 'Name_Relative', 'Identifier', 'VarLikeIdentifier', 'Arg', 'Param',
    'Stmt_Expression', 'Stmt_Nop', 'ArrayItem', 'InterpolatedStringPart', 'MatchArm', 'Const', 'PropertyItem',
    'StaticVar', 'UseItem', 'VariadicPlaceholder', 'DeclareItem', 'Stmt_Catch', 'AttributeGroup', 'Expr_ConstFetch', 'Expr_Variable',
    'Scalar_String', 'Scalar_Int', 'Stmt_InlineHTML', 'PropertyHook', 'ClosureUse', 'Stmt_Case',
];
const BUILTIN_TYPES = ['int', 'float', 'string', 'bool', 'array', 'callable', 'iterable', 'object', 'mixed',
    'void', 'never', 'null', 'false', 'true', 'static', 'self', 'parent'];

function parse_source(string $source): array
{
    $code = str_starts_with(ltrim($source), '<?php') ? $source : "<?php\n" . $source;
    $parser = (new ParserFactory())->createForHostVersion();
    $ast = $parser->parse($code) ?? [];
    return $ast;
}

function internal_function(string $name): bool
{
    return function_exists($name) && (new ReflectionFunction($name))->isInternal();
}

function internal_class(string $name): ?string
{
    foreach (['class_exists', 'interface_exists', 'enum_exists'] as $exists) {
        if ($exists($name, false)) {
            $reflection = new ReflectionClass($name);
            return $reflection->isInternal() ? $reflection->getName() : null;
        }
    }
    return null;
}

function internal_constants(): array
{
    static $constants = null;
    if ($constants === null) {
        $constants = [];
        foreach (get_defined_constants(true) as $extension => $named) {
            if ($extension !== 'user') {
                $constants += array_fill_keys(array_keys($named), true);
            }
        }
    }
    return $constants;
}

final class Features extends NodeVisitorAbstract
{
    public array $found = [];
    private array $defined = [];
    private array $classStack = [];

    public function __construct(array $ast)
    {
        foreach ((new PhpParser\NodeFinder())->findInstanceOf($ast, Stmt\Function_::class) as $function) {
            $this->defined[$function->name->toLowerString()] = true;
        }
    }

    private function add(string $feature): void
    {
        $this->found[$feature] = true;
    }

    private function className(Node $name): void
    {
        if (!$name instanceof Name) {
            return;
        }
        $lower = $name->toLowerString();
        if (in_array($lower, ['self', 'static', 'parent'], true)) {
            return;
        }
        $resolved = $name->getAttribute('resolvedName');
        $candidates = [$resolved instanceof Name ? $resolved->toString() : $name->toString(), $name->getLast()];
        foreach ($candidates as $candidate) {
            $class = internal_class($candidate);
            if ($class !== null) {
                $this->add('class:' . $class);
                return;
            }
        }
    }

    private function type(?Node $type): void
    {
        if ($type === null) {
            return;
        }
        if ($type instanceof Node\Identifier && in_array($type->toLowerString(), BUILTIN_TYPES, true)) {
            $this->add('type:' . $type->toLowerString());
        } elseif ($type instanceof Name) {
            if (in_array($type->toLowerString(), BUILTIN_TYPES, true)) {
                $this->add('type:' . $type->toLowerString());
            } else {
                $this->className($type);
            }
        } elseif ($type instanceof Node\NullableType) {
            $this->type($type->type);
        } elseif ($type instanceof Node\UnionType || $type instanceof Node\IntersectionType) {
            foreach ($type->types as $member) {
                $this->type($member);
            }
        }
    }

    private function modifiers(int $flags): void
    {
        $names = [
            Stmt\Class_::MODIFIER_READONLY => 'readonly', Stmt\Class_::MODIFIER_ABSTRACT => 'abstract',
            Stmt\Class_::MODIFIER_FINAL => 'final', Stmt\Class_::MODIFIER_STATIC => 'static',
            Stmt\Class_::MODIFIER_PRIVATE => 'private', Stmt\Class_::MODIFIER_PROTECTED => 'protected',
        ];
        foreach ($names as $flag => $name) {
            if ($flags & $flag) {
                $this->add('mod:' . $name);
            }
        }
        if (defined('PhpParser\Modifiers::PRIVATE_SET') && ($flags & PhpParser\Modifiers::PRIVATE_SET)) {
            $this->add('mod:private(set)');
        }
        if (defined('PhpParser\Modifiers::PROTECTED_SET') && ($flags & PhpParser\Modifiers::PROTECTED_SET)) {
            $this->add('mod:protected(set)');
        }
    }

    public function enterNode(Node $node)
    {
        if ($node instanceof Stmt\Expression && $node->expr instanceof Expr\FuncCall
            && $node->expr->name instanceof Name && $node->expr->name->toLowerString() === 'assert') {
            // The scaffold every concept code block verifies itself with: what
            // an assert(...) statement holds is the claim, not the lesson.
            return PhpParser\NodeVisitor::DONT_TRAVERSE_CHILDREN;
        }
        $kind = $node->getType();
        $relative = ($node instanceof Expr\StaticCall || $node instanceof Expr\ClassConstFetch
            || $node instanceof Expr\StaticPropertyFetch)
            && $node->class instanceof Name
            && in_array($node->class->toLowerString(), ['self', 'static', 'parent'], true);
        // `$a ?: $b` is its own construct (taught with ?? and ??=), not the
        // full ternary: it is reported as syntax:short-ternary alone.
        $elvis = $node instanceof Expr\Ternary && $node->if === null;
        if (!in_array($kind, TRIVIAL, true) && !$relative && !$elvis) { // self::/parent::/static:: are syntax features
            $this->add('node:' . $kind);
        }
        if ($node instanceof Stmt\Class_) {
            $this->classStack[] = $node;
            $this->modifiers($node->flags);
            if ($node->extends) {
                $this->className($node->extends);
            }
            foreach ($node->implements as $interface) {
                $this->className($interface);
            }
        }
        if ($node instanceof Stmt\Interface_) {
            foreach ($node->extends as $interface) {
                $this->className($interface);
            }
        }
        if ($node instanceof Stmt\Enum_) {
            foreach ($node->implements as $interface) {
                $this->className($interface);
            }
            if ($node->scalarType !== null) {
                $this->add('syntax:backed-enum');
            }
        }
        if ($node instanceof Expr\FuncCall) {
            if ($node->name instanceof Name) {
                $name = strtolower($node->name->getLast());
                if (!isset($this->defined[$name]) && internal_function($name)) {
                    $this->add('fn:' . $name);
                }
            }
            if ($node->isFirstClassCallable()) {
                $this->add('syntax:first-class-callable');
            }
        }
        if (($node instanceof Expr\MethodCall || $node instanceof Expr\StaticCall) && $node->isFirstClassCallable()) {
            $this->add('syntax:first-class-callable');
        }
        if ($node instanceof Expr\MethodCall && $node->var instanceof Expr\Variable && $node->var->name === 'this'
            && $node->name instanceof Node\Identifier && $this->inTestCase()
            && preg_match('/^(assert|expect)/', $node->name->toString())) {
            $this->add('phpunit:' . $node->name->toString());
        }
        if ($node instanceof Expr\New_ || $node instanceof Expr\StaticCall || $node instanceof Expr\StaticPropertyFetch
            || $node instanceof Expr\Instanceof_) {
            $this->className($node->class);
        }
        if ($node instanceof Expr\ClassConstFetch) {
            $this->className($node->class);
            if ($node->name instanceof Node\Identifier && $node->name->toLowerString() === 'class') {
                if (!$node->class instanceof Name) {
                    $this->add('syntax:$expr::class');
                } elseif (in_array($node->class->toLowerString(), ['self', 'static', 'parent'], true)) {
                    $this->add('syntax:' . $node->class->toLowerString() . '::class');
                } else {
                    $this->add('syntax:Name::class');
                }
            }
            if ($node->class instanceof Name && $node->class->toLowerString() === 'static') {
                $this->add('syntax:static::');
            }
        }
        if (($node instanceof Expr\StaticCall || $node instanceof Expr\StaticPropertyFetch) && $node->class instanceof Name) {
            $lower = $node->class->toLowerString();
            if (in_array($lower, ['static', 'parent', 'self'], true)) {
                $this->add('syntax:' . $lower . '::');
            }
        }
        if ($node instanceof Expr\New_ && $node->class instanceof Name && $node->class->toLowerString() === 'static') {
            $this->add('syntax:new static');
        }
        if ($node instanceof Stmt\Catch_) {
            foreach ($node->types as $type) {
                $this->className($type);
            }
            if (count($node->types) > 1) {
                $this->add('syntax:multi-catch');
            }
            if ($node->var === null) {
                $this->add('syntax:catch-without-variable');
            }
        }
        if ($node instanceof Node\Attribute) {
            $this->className($node->name);
        }
        if ($node instanceof Expr\ConstFetch) {
            $name = $node->name->getLast();
            if (!in_array(strtolower($name), ['true', 'false', 'null'], true) && isset(internal_constants()[$name])) {
                $this->add('const:' . $name);
            }
        }
        if ($node instanceof Node\Param) {
            $this->type($node->type);
            if ($node->variadic) {
                $this->add('syntax:variadic-param');
            }
            if ($node->byRef) {
                $this->add('syntax:by-ref-param');
            }
            if ($node->flags !== 0) {
                $this->add('syntax:promoted-param');
                $this->modifiers($node->flags);
            }
            if ($node->default !== null) {
                $this->add('syntax:default-param');
            }
        }
        if ($node instanceof Node\Arg) {
            if ($node->name !== null) {
                $this->add('syntax:named-arg');
            }
            if ($node->unpack) {
                $this->add('syntax:spread-arg');
            }
        }
        if ($node instanceof Node\ArrayItem) {
            if ($node->unpack) {
                $this->add('syntax:spread-array');
            }
            if ($node->byRef) {
                $this->add('syntax:by-ref-array-item');
            }
        }
        if ($node instanceof Stmt\Function_ || $node instanceof Stmt\ClassMethod || $node instanceof Expr\Closure
            || $node instanceof Expr\ArrowFunction) {
            $this->type($node->returnType);
            if ($node->byRef) {
                $this->add('syntax:return-by-ref');
            }
            if (($node instanceof Expr\Closure || $node instanceof Expr\ArrowFunction) && $node->static) {
                $this->add('syntax:static-closure');
            }
        }
        if ($node instanceof Stmt\ClassMethod) {
            $this->modifiers($node->flags);
        }
        if ($node instanceof Stmt\Property || $node instanceof Stmt\ClassConst) {
            $this->modifiers($node->flags);
            if ($node instanceof Stmt\Property) {
                $this->type($node->type);
            }
        }
        if ($node instanceof Expr\ClosureUse && $node->byRef) {
            $this->add('syntax:use-by-ref');
        }
        if ($node instanceof Stmt\Foreach_) {
            if ($node->byRef) {
                $this->add('syntax:foreach-by-ref');
            }
            if ($node->keyVar !== null) {
                $this->add('syntax:foreach-key');
            }
            if ($node->valueVar instanceof Expr\List_ || $node->valueVar instanceof Expr\Array_) {
                $this->add('syntax:foreach-destructure');
            }
        }
        if ($node instanceof Stmt\Declare_) {
            foreach ($node->declares as $declare) {
                $this->add('syntax:declare-' . $declare->key->toLowerString());
            }
        }
        if ($node instanceof Expr\Ternary && $node->if === null) {
            $this->add('syntax:short-ternary');
        }
        if ($node instanceof Expr\ArrayDimFetch && $node->dim === null) {
            $this->add('syntax:append');
        }
        if ($node instanceof Expr\Array_ && $node->getAttribute('kind') === Expr\Array_::KIND_LONG) {
            $this->add('syntax:array()');
        }
        if ($node instanceof Expr\List_ && $node->getAttribute('kind') === Expr\List_::KIND_LIST) {
            $this->add('syntax:list()');
        }
        if ($node instanceof Scalar\String_ && $node->getAttribute('kind') === Scalar\String_::KIND_NOWDOC) {
            $this->add('syntax:nowdoc');
        }
        if ($node instanceof Scalar\InterpolatedString && $node->getAttribute('kind') === Scalar\String_::KIND_HEREDOC) {
            $this->add('syntax:heredoc');
        }
        if ($node instanceof Name\FullyQualified) { // typed by the author: NameResolver here only annotates
            $this->add('syntax:fully-qualified-name');
        }
        return null;
    }

    public function leaveNode(Node $node)
    {
        if ($node instanceof Stmt\Class_) {
            array_pop($this->classStack);
        }
        return null;
    }

    private function inTestCase(): bool
    {
        foreach ($this->classStack as $class) {
            if ($class->extends !== null && str_ends_with($class->extends->toString(), 'TestCase')) {
                return true;
            }
        }
        return false;
    }
}

function features(string $source): array
{
    $ast = parse_source($source);
    $collector = new Features($ast);
    $traverser = new NodeTraverser();
    $traverser->addVisitor(new NameResolver(null, ['preserveOriginalNames' => true, 'replaceNodes' => false]));
    $traverser->addVisitor($collector);
    $traverser->traverse($ast);
    $found = array_keys($collector->found);
    sort($found);
    return $found;
}

/**
 * Behaviour-preserving rewrites, each removing one construct. A rewrite that
 * finds nothing to change yields no mutant.
 */
final class Rewrite extends NodeVisitorAbstract
{
    public int $changed = 0;

    public function __construct(private string $rewrite)
    {
    }

    private static function call(string $name, array $args): Expr\FuncCall
    {
        return new Expr\FuncCall(new Name\FullyQualified($name), array_map(fn ($a) => new Node\Arg($a), $args));
    }

    public function leaveNode(Node $node)
    {
        $result = $this->apply($node);
        if ($result !== null) {
            $this->changed++;
        }
        return $result;
    }

    private function apply(Node $node): ?Node
    {
        switch ($this->rewrite) {
            case 'match-to-ternary':
                if ($node instanceof Expr\Match_) {
                    $default = new Expr\Throw_(new Expr\New_(new Name\FullyQualified('UnhandledMatchError')));
                    $chain = $default;
                    foreach (array_reverse($node->arms) as $arm) {
                        if ($arm->conds === null) {
                            $chain = $arm->body;
                            continue;
                        }
                        $test = null;
                        foreach ($arm->conds as $cond) {
                            $one = new Expr\BinaryOp\Identical($node->cond, $cond);
                            $test = $test === null ? $one : new Expr\BinaryOp\BooleanOr($test, $one);
                        }
                        $chain = new Expr\Ternary($test, $arm->body, $chain);
                    }
                    return $chain;
                }
                return null;
            case 'coalesce-to-isset':
                if ($node instanceof Expr\BinaryOp\Coalesce) {
                    return new Expr\Ternary(new Expr\Isset_([$node->left]), $node->left, $node->right);
                }
                return null;
            case 'arrow-to-closure':
                if ($node instanceof Expr\ArrowFunction) {
                    $params = [];
                    foreach ($node->params as $param) {
                        $params[$param->var->name] = true;
                    }
                    $uses = [];
                    foreach ((new PhpParser\NodeFinder())->findInstanceOf([$node->expr], Expr\Variable::class) as $var) {
                        if (is_string($var->name) && $var->name !== 'this' && !isset($params[$var->name])) {
                            $uses[$var->name] = new Expr\ClosureUse(new Expr\Variable($var->name));
                        }
                    }
                    return new Expr\Closure([
                        'static' => $node->static, 'byRef' => $node->byRef, 'params' => $node->params,
                        'uses' => array_values($uses), 'returnType' => $node->returnType,
                        'stmts' => [new Stmt\Return_($node->expr)],
                    ]);
                }
                return null;
            case 'interpolation-to-concat':
                if ($node instanceof Scalar\InterpolatedString) {
                    $out = null;
                    foreach ($node->parts as $part) {
                        $piece = $part instanceof Node\InterpolatedStringPart ? new Scalar\String_($part->value) : $part;
                        $out = $out === null ? $piece : new Expr\BinaryOp\Concat($out, $piece);
                    }
                    return $out ?? new Scalar\String_('');
                }
                return null;
            case 'nullsafe-to-ternary':
                if ($node instanceof Expr\NullsafeMethodCall) {
                    return new Expr\Ternary(new Expr\BinaryOp\Identical($node->var, new Expr\ConstFetch(new Name('null'))),
                        new Expr\ConstFetch(new Name('null')), new Expr\MethodCall($node->var, $node->name, $node->args));
                }
                if ($node instanceof Expr\NullsafePropertyFetch) {
                    return new Expr\Ternary(new Expr\BinaryOp\Identical($node->var, new Expr\ConstFetch(new Name('null'))),
                        new Expr\ConstFetch(new Name('null')), new Expr\PropertyFetch($node->var, $node->name));
                }
                return null;
            case 'intdiv-to-cast':
                if ($node instanceof Expr\FuncCall && $node->name instanceof Name && $node->name->toLowerString() === 'intdiv'
                    && count($node->args) === 2) {
                    return new Expr\Cast\Int_(new Expr\BinaryOp\Div($node->args[0]->value, $node->args[1]->value));
                }
                return null;
            case 'str-contains-to-strpos':
                if ($node instanceof Expr\FuncCall && $node->name instanceof Name && count($node->args) === 2) {
                    [$haystack, $needle] = [$node->args[0]->value, $node->args[1]->value];
                    $false = new Expr\ConstFetch(new Name('false'));
                    switch ($node->name->toLowerString()) {
                        case 'str_contains':
                            return new Expr\BinaryOp\NotIdentical(self::call('strpos', [$haystack, $needle]), $false);
                        case 'str_starts_with':
                            return new Expr\BinaryOp\Identical(self::call('strncmp', [$haystack, $needle, self::call('strlen', [$needle])]), new Scalar\Int_(0));
                    }
                }
                return null;
            case 'instanceof-to-is-a':
                if ($node instanceof Expr\Instanceof_ && $node->class instanceof Name) {
                    return self::call('is_a', [$node->expr, new Expr\ClassConstFetch($node->class, 'class')]);
                }
                return null;
            case 'first-class-to-closure':
                if ($node instanceof Expr\FuncCall && $node->isFirstClassCallable() && $node->name instanceof Name) {
                    return new Scalar\String_($node->name->toString());
                }
                return null;
            case 'drop-readonly':
                if (($node instanceof Stmt\Property || $node instanceof Node\Param || $node instanceof Stmt\Class_)
                    && ($node->flags & Stmt\Class_::MODIFIER_READONLY)) {
                    $node->flags &= ~Stmt\Class_::MODIFIER_READONLY;
                    if ($node instanceof Node\Param && $node->flags === 0) {
                        $node->flags = Stmt\Class_::MODIFIER_PUBLIC;
                    }
                    return $node;
                }
                return null;
        }
        return null;
    }
}

final class StatementRewrite extends NodeVisitorAbstract
{
    public int $changed = 0;

    public function __construct(private string $rewrite, private array $calls = [])
    {
    }

    public function leaveNode(Node $node)
    {
        if ($this->rewrite === 'yield-from-to-foreach' && $node instanceof Stmt\Expression && $node->expr instanceof Expr\YieldFrom) {
            $this->changed++;
            $key = new Expr\Variable('__k');
            $value = new Expr\Variable('__v');
            return new Stmt\Foreach_($node->expr->expr, $value, [
                'keyVar' => $key,
                'stmts' => [new Stmt\Expression(new Expr\Yield_($value, $key))],
            ]);
        }
        if ($this->rewrite === 'drop-strict-types' && $node instanceof Stmt\Declare_) {
            $this->changed++;
            return PhpParser\NodeVisitor::REMOVE_NODE;
        }
        if ($this->rewrite === 'drop-call' && $node instanceof Stmt\Expression && $node->expr instanceof Expr\FuncCall
            && $node->expr->name instanceof Name && in_array($node->expr->name->toLowerString(), $this->calls, true)) {
            $this->changed++;
            return PhpParser\NodeVisitor::REMOVE_NODE;
        }
        return null;
    }
}

const STATEMENT_REWRITES = ['yield-from-to-foreach', 'drop-strict-types', 'drop-call'];

function mutants(string $source, array $rewrites, array $calls): array
{
    $out = [];
    $printer = new Standard();
    foreach ($rewrites as $rewrite) {
        try {
            $ast = parse_source($source);
        } catch (PhpParser\Error) {
            return [];
        }
        $visitor = in_array($rewrite, STATEMENT_REWRITES, true)
            ? new StatementRewrite($rewrite, array_map('strtolower', $calls))
            : new Rewrite($rewrite);
        $traverser = new NodeTraverser();
        $traverser->addVisitor($visitor);
        $ast = $traverser->traverse($ast);
        if ($visitor->changed > 0) {
            $out[] = ['rewrite' => $rewrite, 'source' => $printer->prettyPrint($ast)];
        }
    }
    return $out;
}

$payload = json_decode(stream_get_contents(STDIN), true);
$results = [];
foreach ($payload['items'] ?? [] as $item) {
    $source = (string) ($item['source'] ?? '');
    try {
        if (($payload['mode'] ?? 'features') === 'mutants') {
            $results[] = ['id' => $item['id'], 'mutants' => mutants($source, $item['rewrites'] ?? [], $item['calls'] ?? [])];
        } else {
            $results[] = ['id' => $item['id'], 'features' => features($source)];
        }
    } catch (Throwable $error) {
        $results[] = ['id' => $item['id'], 'error' => $error->getMessage()];
    }
}
echo json_encode($results, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE), "\n";
