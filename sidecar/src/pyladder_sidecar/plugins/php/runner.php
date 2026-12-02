<?php
/*
 * Child-process runner for one PHP grading payload (spec §5.3, plan S3.1).
 *
 * Spawned by pyladder_sidecar/plugins/php/sandbox.py as
 *     php -n -d zend.assertions=1 -d assert.exception=1 -d memory_limit=512M \
 *         runner.php <verdict-path>
 * under RLIMIT_CPU and a wall clock the parent enforces. It reads one JSON
 * payload on stdin:
 *
 *     {"setup": ["<php>", ...], "source": "<learner php>",
 *      "checks": ["assert(f(1) === 1)", ...], "collect_all": false,
 *      "namespace": "Learner"}
 *
 * and runs setup, then source, then each check, in one global scope. With
 * `namespace` (the default for an atom, design D20 and engine item E16) all
 * three run inside that namespace, so an answer's `function clamp()` never
 * collides with a function a new PHP release adds; see namespaced(). The
 * parent starts this process in a fresh, writable folder that holds only the
 * atom's `run_spec.files` (E3), and sys_get_temp_dir() names it. A check is
 * ONE PHP STATEMENT (normally an `assert(...)` call); a missing trailing `;` is
 * added. A statement rather than an expression, so a check can bind a value and
 * assert on it, exactly like a Python check is an `assert` statement.
 *
 * With `"diagnostics": true` (engine item E2, set for an atom with
 * `expect_diagnostics` or `expect_stdout`) the parent runs php with
 * `display_errors=stderr`, and the learner's source runs as `php` runs a
 * script: only a ParseError is caught, so an uncaught exception is a real
 * `Fatal error` on stderr, and the shutdown functions (the runner's, then the
 * learner's) still run. When the source died that way, the runner's shutdown
 * hook runs the checks there, in function scope (a check reads the tree, or a
 * variable through $GLOBALS), so an atom that expects a Fatal can still require
 * a construct. The parent grades stderr and stdout.
 *
 * With `"timing": {"new": "<php>", "old": "<php>"}` (engine item E17), once
 * every check has passed, the runner times the two statements in turn, new
 * then old, for Pyladder::ROUNDS rounds, where the checks run (the payload's
 * namespace, the global scope), and adds each round's seconds to the verdict
 * as `"timing": {"new": [...], "old": [...]}`. The parent grades the ratio
 * (pyladder_sidecar/timing.py); nothing here compares times. A throw from
 * `new` fails the answer; a throw from `old` is the atom's fault.
 *
 * The verdict has the Python runner's shape and goes to <verdict-path>, never
 * to stdout: whatever the learner echoes stays on stdout, which the parent
 * returns as their output. So an `echo` can never corrupt the verdict.
 *
 *     {"passed": true}
 *     {"passed": false, "reason": "..."}
 *     {"passed": false, "reason": "...", "parse_error": {kind, msg, lineno, offset, text}}
 *     {"passed": false, "results": [{"ordinal": 0, "passed": true}, ...]}   (collect_all)
 *     {"passed": false, "reason": "Fatal error: ...", "fatal": true}     (the program died)
 *     {"passed": true, "timing": {"new": [0.0001, ...], "old": [0.12, ...]}}   (timing)
 *
 * `results` never carries a reason: on APPLY the check text is the constraint
 * being withheld.
 *
 * A syntax error is caught as the ParseError that eval() throws, not found by a
 * `php -l` pre-pass: a pre-pass is a second PHP process (~50 ms, doubling the
 * cost of every answer), and eval's ParseError already carries the line, counted
 * within the learner's own source.
 *
 * Construct checks ("did the learner write a do-while?") read the learner's
 * syntax tree, the way Python's checks read `ast`, never the source text: a
 * keyword in a comment or a string is not a node, and whitespace is not part of
 * the tree. The tree comes from nikic/php-parser (vendored under vendor/, see
 * vendor/README.md). PHP stays the authority on syntax: the source is eval'd
 * first, and only a source that compiled reaches a construct check. The API,
 * for use inside a check:
 *
 *     Pyladder::uses(string $class, ?callable $where = null, $in = null, ?bool $live = null): bool
 *     Pyladder::count(string $class, ?callable $where = null, $in = null, ?bool $live = null): int
 *     Pyladder::nodes(string $class, ?callable $where = null, $in = null, ?bool $live = null): array
 *     Pyladder::ast(): array            the learner's statements (php-parser nodes)
 *     Pyladder::tokens(Node $node): array   a node's code tokens (PhpParser\Token),
 *                                       for a spelling the tree does not keep
 *                                       (`endif;` versus `}`)
 *     Pyladder::runAsFile(): string     what the source prints when run as a
 *                                       standalone .php file (opening tag honoured)
 *
 * `$class` is a php-parser node class; a name without the `PhpParser\` prefix is
 * read under `PhpParser\Node\`, so 'Stmt\Do_', 'Expr\Match_', 'Expr\Ternary',
 * 'Scalar\String_', 'MatchArm' all work. `$where` filters the matches; `$in`
 * (a node or a list of nodes) limits the search to that subtree. A
 * `Stmt\Nop` (php-parser's placeholder for a trailing comment) is never
 * reported, so a comment cannot change a count. Examples:
 *
 *     assert(Pyladder::uses('Stmt\Do_'));
 *     assert(Pyladder::count('Stmt') === 1);                      // one statement
 *     assert(Pyladder::uses('Expr\Match_', fn($m) => count($m->arms) === 2));
 *     assert(Pyladder::uses('Stmt\Break_', fn($b) => $b->num?->value === 2));
 *
 * `live: true` (opt-in) counts only nodes on reachable code, so a construct
 * under `if (false)`, after a `return`, in a function nothing calls, or in a
 * statement whose value is thrown away (`$unused = ...;`) does not satisfy the
 * check. The analysis is static and its limits are listed in reachability.php:
 *
 *     assert(Pyladder::uses('Expr\YieldFrom', live: true));
 *
 * `Pyladder::$live` sets the default for checks that pass no `live` argument;
 * it is for audits (tools/quality_audit.py sets it in setup), not for atoms,
 * which name `live: true` in the check itself.
 */

// Setup, source and checks run at the TOP LEVEL of this file, so they share the
// global scope a real PHP script has (`global $x` in a learner's function sees a
// setup variable). The runner's own state therefore lives in static properties,
// out of reach of any variable the learner happens to name `$checks`.
final class Pyladder
{
    public const OUTPUT_LIMIT = 16384; // bytes of learner output kept per check

    public static string $verdictPath = '';
    public static array $payload = [];
    public static ?array $verdict = null;
    public static array $results = [];
    public static int $ordinal = 0;
    public static int $budget = self::OUTPUT_LIMIT;
    public static bool $written = false;
    public static bool $sourceRan = false;
    /** The default for `live` when a check passes none (audits only; see the header). */
    public static bool $live = false;

    public const PARSER = __DIR__ . '/vendor/nikic/php-parser/lib/';
    public const ROUNDS = 3;

    public static array $timing = ['new' => [], 'old' => []];
    public static int $round = 0;
    public static string $side = 'new';
    public static int $started = 0;

    // Private, and filled before the learner's code runs, so an answer cannot
    // rewrite the source or the tree its construct checks read.
    private static ?array $ast = null;
    private static array $tokens = [];
    private static ?string $astError = null;
    private static string $learnerSource = '';
    private static ?SplObjectStorage $liveNodes = null;

    public static function begin(array $payload): void
    {
        self::$payload = $payload;
        self::$learnerSource = (string) ($payload['source'] ?? '');
    }

    public static function write(array $verdict): void
    {
        if (self::$written) {
            return;
        }
        self::$written = true;
        file_put_contents(
            self::$verdictPath,
            json_encode($verdict, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE)
        );
    }

    /** The learner's output, capped per check so an echo loop cannot flood the parent. */
    public static function cap(string $chunk): string
    {
        if (self::$budget <= 0) {
            return '';
        }
        if (strlen($chunk) <= self::$budget) {
            self::$budget -= strlen($chunk);
            return $chunk;
        }
        $kept = substr($chunk, 0, self::$budget);
        self::$budget = 0;
        return $kept . "\n[output truncated]\n";
    }

    public static function setup(): string
    {
        return implode("\n", self::$payload['setup'] ?? []);
    }

    /** The learner's source as eval() code. `<?php` is optional. */
    public static function source(): string
    {
        $source = (string) (self::$payload['source'] ?? '');
        $opened = str_starts_with(ltrim($source), '<?php');
        $code = self::namespaced($opened ? $source : '<?php ' . $source, false);
        return $opened ? '?>' . $code : substr($code, strlen('<?php '));
    }

    /** Setup as eval() code, in the payload's namespace. */
    public static function setupCode(): string
    {
        return substr(self::namespaced('<?php ' . self::setup(), true), strlen('<?php '));
    }

    /**
     * `$code` (which starts with `<?php`) inside the payload's namespace, or as
     * given when the payload names none (design D20, engine item E16).
     *
     * `namespace X;` goes before the first statement: after the opening tag,
     * comments and any `declare(...);` (strict_types must stay first), on the
     * same line, so a syntax error keeps its line number. Code that declares a
     * namespace of its own keeps it, and code with text before its opening tag
     * (which PHP prints, so no namespace may follow it) runs as given.
     *
     * Curriculum code (setup, checks) also imports `Pyladder` and `PhpParser`,
     * so the tree API and node class names read as they do at the top level.
     * Any other class a check names resolves inside the namespace (classes do
     * not fall back to the global one): a check writes `\Closure`, not `Closure`.
     */
    public static function namespaced(string $code, bool $curriculum): string
    {
        $namespace = self::$payload['namespace'] ?? null;
        if (!is_string($namespace) || $namespace === '') {
            return $code;
        }
        $tokens = PhpToken::tokenize($code);
        foreach ($tokens as $token) {
            if ($token->is(T_NAMESPACE)) {
                return $code;
            }
        }
        $skip = [T_OPEN_TAG, T_WHITESPACE, T_COMMENT, T_DOC_COMMENT];
        $i = 0;
        $count = count($tokens);
        while ($i < $count) {
            if ($tokens[$i]->is($skip)) {
                $i++;
            } elseif ($tokens[$i]->is(T_INLINE_HTML)) {
                return $code;
            } elseif ($tokens[$i]->is(T_DECLARE)) {
                $depth = 0;
                do {
                    $depth += $tokens[$i]->is('(') ? 1 : ($tokens[$i]->is(')') ? -1 : 0);
                    $i++;
                } while ($i < $count && ($depth > 0 || !$tokens[$i - 1]->is(')')));
                while ($i < $count && $tokens[$i]->is($skip)) {
                    $i++;
                }
                if ($i >= $count || !$tokens[$i]->is(';')) {
                    return $code; // a block declare: left as written
                }
                $i++;
            } else {
                break;
            }
        }
        $at = $i < $count ? $tokens[$i]->pos : strlen($code);
        $prelude = 'namespace ' . $namespace . '; '
            . ($curriculum ? 'use Pyladder; use PhpParser; ' : '');
        return substr($code, 0, $at) . $prelude . substr($code, $at);
    }

    public static function checks(): array
    {
        return array_values(self::$payload['checks'] ?? []);
    }

    /** Check number $ordinal as one statement; a missing trailing `;` is added. */
    public static function check(int $ordinal): string
    {
        self::$budget = self::OUTPUT_LIMIT;
        $code = rtrim(self::checks()[$ordinal]);
        $code = str_ends_with($code, ';') || str_ends_with($code, '}') ? $code : $code . ';';
        return substr(self::namespaced('<?php ' . $code, true), strlen('<?php '));
    }

    public static function oneLine(string $text): string
    {
        return trim(preg_replace('/\s+/', ' ', $text));
    }

    public static function reason(Throwable $error): string
    {
        return get_class($error) . ': ' . $error->getMessage();
    }

    public static function parseError(ParseError $error): array
    {
        $lines = explode("\n", (string) (self::$payload['source'] ?? ''));
        $line = $error->getLine();
        return [
            'passed' => false,
            'reason' => 'ParseError: ' . $error->getMessage(),
            'parse_error' => [
                'kind' => 'ParseError',
                'msg' => $error->getMessage(),
                'lineno' => $line,
                'offset' => null,
                'text' => $lines[$line - 1] ?? null,
            ],
        ];
    }

    public static function failedCheck(Throwable $error): array
    {
        $check = self::oneLine(self::checks()[self::$ordinal]);
        if ($error instanceof AssertionError) {
            return ['passed' => false, 'reason' => 'assertion failed: ' . $check];
        }
        return [
            'passed' => false,
            'reason' => 'error while checking `' . $check . '`: ' . self::reason($error),
        ];
    }

    /** Do any of the checks read the syntax tree? Only then is php-parser loaded. */
    public static function needsAst(): bool
    {
        return preg_match('/Pyladder::(ast|nodes|uses|count|tokens)\(/', implode("\n", self::checks())) === 1;
    }

    /**
     * Parse the learner's source with php-parser, once, before it runs.
     *
     * A source php-parser refuses is left for eval() to report: PHP, not the
     * parser, decides what is a syntax error. Only a check that reaches the
     * tree after a successful eval would see `$astError`.
     */
    public static function prepareAst(): void
    {
        spl_autoload_register(static function (string $class): void {
            if (str_starts_with($class, 'PhpParser\\')) {
                $file = self::PARSER . str_replace('\\', '/', $class) . '.php';
                if (is_file($file)) {
                    require $file;
                }
            }
        });
        $source = self::$learnerSource;
        $code = str_starts_with(ltrim($source), '<?php') ? $source : '<?php ' . $source;
        try {
            $parser = (new PhpParser\ParserFactory())->createForHostVersion();
            self::$ast = $parser->parse($code) ?? [];
            self::$tokens = $parser->getTokens();
        } catch (PhpParser\Error $error) {
            self::$astError = $error->getMessage();
        }
    }

    /** The learner's statements as php-parser nodes. */
    public static function ast(): array
    {
        if (self::$ast === null && self::$astError === null) {
            self::prepareAst();
        }
        if (self::$ast === null) {
            throw new RuntimeException('php-parser could not read the source: ' . self::$astError);
        }
        return self::$ast;
    }

    /** Every node of class `$class` (short names read under PhpParser\Node\). */
    public static function nodes(string $class, ?callable $where = null, mixed $in = null, ?bool $live = null): array
    {
        $scope = $in ?? self::ast();
        $alive = ($live ?? self::$live) ? self::liveNodes() : null;
        $class = str_starts_with(ltrim($class, '\\'), 'PhpParser\\')
            ? ltrim($class, '\\')
            : 'PhpParser\\Node\\' . $class;
        if (!class_exists($class) && !interface_exists($class)) {
            throw new InvalidArgumentException('no php-parser node class ' . $class);
        }
        $found = (new PhpParser\NodeFinder())->find(
            is_array($scope) ? $scope : [$scope],
            static fn ($node) => $node instanceof $class
                && !$node instanceof PhpParser\Node\Stmt\Nop
                && ($alive === null || isset($alive[$node]))
                && ($where === null || $where($node))
        );
        return array_values($found);
    }

    public static function uses(string $class, ?callable $where = null, mixed $in = null, ?bool $live = null): bool
    {
        return self::nodes($class, $where, $in, $live) !== [];
    }

    public static function count(string $class, ?callable $where = null, mixed $in = null, ?bool $live = null): int
    {
        return count(self::nodes($class, $where, $in, $live));
    }

    /**
     * The learner's reachable nodes (reachability.php), computed once. The
     * roots are the top level and the functions the checks or setup name.
     */
    private static function liveNodes(): SplObjectStorage
    {
        if (self::$liveNodes === null) {
            require_once __DIR__ . '/reachability.php';
            self::$liveNodes = PyladderLiveness::of(
                self::ast(),
                self::setup() . "\n" . implode("\n", self::checks())
            );
        }
        return self::$liveNodes;
    }

    /** A node's own tokens, without whitespace and comments. */
    public static function tokens(PhpParser\Node $node): array
    {
        self::ast();
        $span = array_slice(
            self::$tokens,
            $node->getStartTokenPos(),
            $node->getEndTokenPos() - $node->getStartTokenPos() + 1
        );
        return array_values(array_filter(
            $span,
            static fn ($token) => !in_array($token->id, [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)
        ));
    }

    /**
     * What the source prints when run as a standalone .php file.
     *
     * eval() treats a source without `<?php` as code, which is kind to
     * snippets; a real file prints such text instead of running it. This runs
     * the learner's source again, from a temp file, so a check can hold the
     * answer to what `php file.php` does. Not for sources that declare a
     * function or class (the second run would redeclare it).
     */
    public static function runAsFile(): string
    {
        $file = tempnam(sys_get_temp_dir(), 'pyladder-php-');
        file_put_contents($file, self::$learnerSource);
        ob_start();
        try {
            (static function (string $__file): void {
                include $__file;
            })($file);
        } finally {
            $printed = (string) ob_get_clean();
            unlink($file);
        }
        return $printed;
    }

    /**
     * The fail-fast checks, run from the shutdown hook after the source died
     * of a fatal in diagnostics mode (E2): the first failure's verdict, or null.
     */
    public static function checksAfterFatal(): ?array
    {
        for (self::$ordinal = 0; self::$ordinal < count(self::checks()); self::$ordinal++) {
            try {
                eval(self::check(self::$ordinal));
            } catch (Throwable $error) {
                return self::failedCheck($error);
            }
        }
        return null;
    }

    /** Is this run timed (E17)? */
    public static function timed(): bool
    {
        return is_array(self::$payload['timing'] ?? null);
    }

    /** Side `$side` of the timing as eval() code; starts its clock. */
    public static function lap(string $side): string
    {
        self::$side = $side;
        self::$budget = self::OUTPUT_LIMIT;
        $code = rtrim((string) (self::$payload['timing'][$side] ?? ''));
        $code = str_ends_with($code, ';') || str_ends_with($code, '}') ? $code : $code . ';';
        $code = substr(self::namespaced('<?php ' . $code, true), strlen('<?php '));
        self::$started = hrtime(true);
        return $code;
    }

    /** Stop the clock of the side that just ran. */
    public static function stop(): void
    {
        self::$timing[self::$side][] = (hrtime(true) - self::$started) / 1e9;
    }

    public static function failedTiming(Throwable $error): array
    {
        $reason = self::reason($error);
        return self::$side === 'new'
            ? ['passed' => false, 'reason' => 'error while timing your version: ' . $reason]
            : ['passed' => false, 'reason' => 'the atom is broken: its old version threw ' . $reason];
    }

    public static function collected(): array
    {
        $passed = true;
        foreach (self::$results as $entry) {
            $passed = $passed && $entry['passed'];
        }
        return ['passed' => $passed, 'results' => self::$results];
    }
}

Pyladder::$verdictPath = $argv[1] ?? '';

// A program that ends early (`exit`, or a fatal error such as exhausted memory)
// never reaches the checks. Without this it would leave no verdict, and the
// parent could not tell the learner why.
register_shutdown_function(function (): void {
    if (Pyladder::$written) {
        return;
    }
    $error = error_get_last();
    $fatal = E_ERROR | E_PARSE | E_CORE_ERROR | E_COMPILE_ERROR | E_USER_ERROR;
    if ($error !== null && ($error['type'] & $fatal)) {
        // An uncaught exception's message carries its stack trace; the first
        // line names the error.
        $message = strtok($error['message'], "\n");
        if (!empty(Pyladder::$payload['diagnostics']) && !Pyladder::$sourceRan) {
            $failed = Pyladder::checksAfterFatal();
            if ($failed !== null) {
                Pyladder::write($failed);
                return;
            }
        }
        Pyladder::write(['passed' => false, 'reason' => 'Fatal error: ' . $message, 'fatal' => true]);
        return;
    }
    Pyladder::write(['passed' => false, 'reason' => 'the program exited before the checks ran']);
});

$__pyladder_payload = json_decode(stream_get_contents(STDIN), true);
if (!is_array($__pyladder_payload)) {
    Pyladder::write(['passed' => false, 'reason' => 'runner received no payload']);
    exit(0);
}
Pyladder::begin($__pyladder_payload);
unset($__pyladder_payload);

if (Pyladder::needsAst()) {
    Pyladder::prepareAst();
}

ob_start([Pyladder::class, 'cap'], 1);

// Setup is curriculum, not the learner's: a failure there is reported plainly,
// never as the learner's syntax error.
if (trim(Pyladder::setup()) !== '') {
    try {
        eval(Pyladder::setupCode());
    } catch (Throwable $__pyladder_error) {
        Pyladder::$verdict = ['passed' => false, 'reason' => 'setup failed: ' . Pyladder::reason($__pyladder_error)];
    }
}

if (Pyladder::$verdict === null && !empty(Pyladder::$payload['diagnostics'])) {
    try {
        eval(Pyladder::source());
    } catch (ParseError $__pyladder_error) {
        Pyladder::$verdict = Pyladder::parseError($__pyladder_error);
    }
    Pyladder::$sourceRan = true;
} elseif (Pyladder::$verdict === null) {
    try {
        eval(Pyladder::source());
    } catch (ParseError $__pyladder_error) {
        Pyladder::$verdict = Pyladder::parseError($__pyladder_error);
    } catch (Throwable $__pyladder_error) {
        Pyladder::$verdict = ['passed' => false, 'reason' => Pyladder::reason($__pyladder_error)];
    }
}

if (Pyladder::$verdict === null && array_key_exists('scratch', Pyladder::$payload)) {
    // APPLY, and so its scratch runs, stay Python-only (constraint C11).
    Pyladder::$verdict = ['passed' => false, 'scratch_unavailable' => 'scratch runs are not available for PHP'];
}

if (Pyladder::$verdict === null && !empty(Pyladder::$payload['collect_all'])) {
    // Every check runs; each is reported by position only, with no reason.
    for (Pyladder::$ordinal = 0; Pyladder::$ordinal < count(Pyladder::checks()); Pyladder::$ordinal++) {
        try {
            eval(Pyladder::check(Pyladder::$ordinal));
            Pyladder::$results[] = ['ordinal' => Pyladder::$ordinal, 'passed' => true];
        } catch (Throwable) {
            Pyladder::$results[] = ['ordinal' => Pyladder::$ordinal, 'passed' => false];
        }
    }
    Pyladder::$verdict = Pyladder::collected();
}

if (Pyladder::$verdict === null) {
    // Fail fast: the first check that throws is named in the reason.
    for (Pyladder::$ordinal = 0; Pyladder::$ordinal < count(Pyladder::checks()); Pyladder::$ordinal++) {
        try {
            eval(Pyladder::check(Pyladder::$ordinal));
        } catch (Throwable $__pyladder_error) {
            Pyladder::$verdict = Pyladder::failedCheck($__pyladder_error);
            break;
        }
    }
}

if (Pyladder::$verdict === null && Pyladder::timed()) {
    // Never on the APPLY path: collect_all set a verdict above.
    try {
        for (Pyladder::$round = 0; Pyladder::$round < Pyladder::ROUNDS; Pyladder::$round++) {
            eval(Pyladder::lap('new'));
            Pyladder::stop();
            eval(Pyladder::lap('old'));
            Pyladder::stop();
        }
        Pyladder::$verdict = ['passed' => true, 'timing' => Pyladder::$timing];
    } catch (Throwable $__pyladder_error) {
        Pyladder::$verdict = Pyladder::failedTiming($__pyladder_error);
    }
}

ob_end_flush();
Pyladder::write(Pyladder::$verdict ?? ['passed' => true]);
