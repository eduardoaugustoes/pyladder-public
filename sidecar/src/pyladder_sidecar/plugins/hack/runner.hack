// PyLadder's Hack runner (engine item E7), run by hhvm inside the warm container.
//
// Hack has no eval, so the sandbox writes this file with the atom's setup and
// checks in place of the two markers below (``plugins/hack/sandbox.py``).
// It sits beside ``root/``, the folder that holds the answer (``answer.hack``)
// and the atom's fixture files, so the typechecker never sees it.
//
// Order: fixtures, setup, the answer, its entry point (output captured), then
// each check in one function scope, so a check reads setup's variables. The
// verdict goes to ``verdict.json`` in the Python shape; before each stage a
// provisional verdict names the stage, so a fatal error that kills hhvm (a
// syntax error in the answer, top-level code, exhausted memory) still says
// where it happened.
//
// A timed atom (engine item E17) gets one more block in place of the third
// marker, after the checks: the atom's `new` and `old` statements, timed in
// turn with microtime (as runtime-and-performance.md section 4 advises for
// hhvm) for three rounds in the checks' scope; each round's seconds go into the verdict as
// `timing`, and the parent grades the ratio (pyladder_sidecar/timing.py).
//
// Construct checks ("did the learner call \intdiv?") read the answer's syntax
// tree, never its text: HHVM's own full-fidelity parser (HH\ffp_parse_string,
// the parser hhast builds on) parses the answer before it loads, so a comment
// or a string is never a node, and spacing is not structure. The API, for use
// inside a check, mirrors the PHP runner's:
//
//     Pyladder::uses(string $kind, ?(function(mixed): bool) $where = null, mixed $in = null): bool
//     Pyladder::count(string $kind, ?(function(mixed): bool) $where = null, mixed $in = null): int
//     Pyladder::nodes(string $kind, ?(function(mixed): bool) $where = null, mixed $in = null): vec<mixed>
//     Pyladder::code(mixed $node): string   a node's code tokens, joined with no
//                                           trivia (comments, spaces): '\strlen'
//
// $kind is a parser node kind ('function_call_expression',
// 'namespace_use_declaration', 'function_declaration'); a node is a dict whose
// fields are named as the parser names them. $where filters the matches; $in
// (a node or a vec of nodes) limits the search to that subtree. Example:
//
//     assert(Pyladder::uses('function_call_expression',
//       $c ==> Pyladder::code($c['function_call_receiver']) === '\intdiv'));
//
// A fourth argument, `true` (Hack has no named arguments), counts only nodes on
// reachable code, as the PHP runner's `live: true` does (review B19: a construct
// under `if (false)` passed five Hack atoms). It is a static approximation over
// the tree, never a trace. A node is DEAD when it sits:
//
//   1. in a branch whose condition is a constant (`true`, `false`, `null`, an
//      integer, maybe in parentheses or under `!`): the body of `if (false)`,
//      the else of `if (true)`, `while (false)`, a `for` whose condition is
//      false, the unchosen arm of a constant ternary, the right side of
//      `false && ...` or `true || ...`;
//   2. after a statement that always leaves its block: return, throw, break,
//      continue, or a block or an if/else whose every branch does.
//
//     assert(Pyladder::uses('as_expression', null, $f, true));

final class PyladderCheckFailed extends \Exception {}

// Hack has no assert(). Checks read as PHP's do: assert(f(2) === 4);
function assert(bool $condition): void {
  if (!$condition) {
    throw new PyladderCheckFailed('assertion failed');
  }
}

final class Pyladder {
  public static string $output = '';
  // Private, and filled once before the answer loads, so an answer cannot
  // replace the tree its construct checks read.
  private static mixed $tree = null;

  public static function parse(string $source): void {
    if (self::$tree === null) {
      self::$tree = \HH\ffp_parse_string($source)['parse_tree'];
    }
  }

  public static function nodes(string $kind, mixed $where = null, mixed $in = null, bool $live = false): vec<mixed> {
    $found = vec[];
    $roots = $in === null ? vec[self::$tree] : (Pyladder::isNode($in) ? vec[$in] : $in);
    foreach ($roots as $root) {
      self::walk($root, $kind, $where, $live, inout $found);
    }
    return $found;
  }

  public static function uses(string $kind, mixed $where = null, mixed $in = null, bool $live = false): bool {
    return \count(self::nodes($kind, $where, $in, $live)) > 0;
  }

  public static function count(string $kind, mixed $where = null, mixed $in = null, bool $live = false): int {
    return \count(self::nodes($kind, $where, $in, $live));
  }

  public static function code(mixed $node): string {
    if (!self::isNode($node)) {
      return '';
    }
    if ($node['kind'] === 'token') {
      return (string)$node['token']['text'];
    }
    $text = '';
    foreach (self::children($node) as $child) {
      $text .= self::code($child);
    }
    return $text;
  }

  private static function isNode(mixed $value): bool {
    return ($value is dict<_, _> || $value is darray<_, _>) && \array_key_exists('kind', $value);
  }

  private static function children(mixed $node): vec<mixed> {
    if (!self::isNode($node) || $node['kind'] === 'token' || $node['kind'] === 'missing') {
      return vec[];
    }
    $fields = $node['kind'] === 'list' ? $node['elements'] : $node;
    $children = vec[];
    foreach ($fields as $value) {
      if (self::isNode($value)) {
        $children[] = $value;
      }
    }
    return $children;
  }

  private static function walk(mixed $node, string $kind, mixed $where, bool $live, inout vec<mixed> $found): void {
    if (!self::isNode($node)) {
      return;
    }
    if ($node['kind'] === $kind && ($where === null || $where($node))) {
      $found[] = $node;
    }
    foreach ($live ? self::liveChildren($node) : self::children($node) as $child) {
      self::walk($child, $kind, $where, $live, inout $found);
    }
  }

  // The constant a condition folds to: true, false, or null when it is not one.
  private static function constant(mixed $node): ?bool {
    if (!self::isNode($node)) {
      return null;
    }
    switch ($node['kind']) {
      case 'parenthesized_expression':
        return self::constant($node['parenthesized_expression_expression'] ?? null);
      case 'list_item':
        return self::constant($node['list_item'] ?? null);
      case 'list':
        // A for loop's condition is a list; its last expression decides.
        $items = self::children($node);
        return \count($items) === 0 ? null : self::constant($items[\count($items) - 1]);
      case 'prefix_unary_expression':
        if (self::code($node['prefix_unary_operator'] ?? null) !== '!') {
          return null;
        }
        $inner = self::constant($node['prefix_unary_operand'] ?? null);
        return $inner === null ? null : !$inner;
      case 'literal':
        $text = \strtolower(self::code($node));
        if ($text === 'true') {
          return true;
        }
        if ($text === 'false' || $text === 'null') {
          return false;
        }
        if (\preg_match('/^[0-9]+$/', $text) === 1) {
          return (int)$text !== 0;
        }
        return null;
      default:
        return null;
    }
  }

  // Whether a statement always leaves its block (rule 2).
  private static function leaves(mixed $node): bool {
    if (!self::isNode($node)) {
      return false;
    }
    switch ($node['kind']) {
      case 'return_statement':
      case 'throw_statement':
      case 'break_statement':
      case 'continue_statement':
        return true;
      case 'compound_statement':
        foreach (self::children($node['compound_statements'] ?? null) as $statement) {
          if (self::leaves($statement)) {
            return true;
          }
        }
        return false;
      case 'if_statement':
        $else = $node['if_else_clause'] ?? null;
        return self::isNode($else) && $else['kind'] === 'else_clause'
          && self::leaves($node['if_statement'] ?? null) && self::leaves($else['else_statement'] ?? null);
      default:
        return false;
    }
  }

  // The children a reachable node can reach (rules 1 and 2).
  private static function liveChildren(mixed $node): vec<mixed> {
    $kind = $node['kind'];
    $dead = keyset[];
    if ($kind === 'if_statement') {
      $test = self::constant($node['if_condition'] ?? null);
      if ($test === false) {
        $dead[] = 'if_statement';
      } else if ($test === true) {
        $dead[] = 'if_else_clause';
        $dead[] = 'if_elseif_clauses';
      }
    } else if ($kind === 'while_statement' && self::constant($node['while_condition'] ?? null) === false) {
      $dead[] = 'while_body';
    } else if ($kind === 'for_statement' && self::constant($node['for_control'] ?? null) === false) {
      $dead[] = 'for_body';
      $dead[] = 'for_end_of_loop';
    } else if ($kind === 'conditional_expression') {
      $test = self::constant($node['conditional_test'] ?? null);
      if ($test === true) {
        $dead[] = 'conditional_alternative';
      } else if ($test === false) {
        $dead[] = 'conditional_consequence';
      }
    } else if ($kind === 'binary_expression') {
      $operator = self::code($node['binary_operator'] ?? null);
      $left = self::constant($node['binary_left_operand'] ?? null);
      if (($operator === '&&' && $left === false) || ($operator === '||' && $left === true)) {
        $dead[] = 'binary_right_operand';
      }
    } else if ($kind === 'list') {
      $children = vec[];
      foreach (self::children($node) as $child) {
        $children[] = $child;
        if (self::leaves($child)) {
          break;
        }
      }
      return $children;
    }
    if ($kind === 'list' || $kind === 'token' || $kind === 'missing') {
      return self::children($node);
    }
    $children = vec[];
    foreach ($node as $field => $value) {
      if (!($field is string && \array_key_exists($field, $dead)) && self::isNode($value)) {
        $children[] = $value;
      }
    }
    return $children;
  }

  // What the answer's entry point printed.
  public static function output(): string {
    return self::$output;
  }

  public static function write(dict<string, mixed> $verdict): void {
    \file_put_contents(__DIR__.'/verdict.json', \json_encode($verdict));
  }

  public static function stage(string $stage, string $reason): void {
    self::write(dict['passed' => false, 'reason' => $reason, 'stage' => $stage]);
  }

  public static function reason(\Throwable $error): string {
    return \get_class($error).': '.$error->getMessage();
  }

  public static function failed(string $check, \Throwable $error): dict<string, mixed> {
    $line = \trim(\preg_replace('/\s+/', ' ', $check));
    if ($error is PyladderCheckFailed) {
      return dict['passed' => false, 'reason' => 'assertion failed: '.$line];
    }
    return dict[
      'passed' => false,
      'reason' => 'error while checking `'.$line.'`: '.self::reason($error),
    ];
  }
}

<<__EntryPoint>>
function pyladder_main(): void {
  $pyladder = \json_decode((string)\file_get_contents(__DIR__.'/payload.json'), true);
  $pyladder_checks = $pyladder['checks'];
  $pyladder_collect_all = (bool)$pyladder['collect_all'];
  Pyladder::stage('fixtures', 'a fixture file did not load');
  foreach ($pyladder['fixtures'] as $pyladder_fixture) {
    require_once __DIR__.'/root/'.$pyladder_fixture;
  }
  Pyladder::stage('setup', 'setup failed: it stopped before it finished');
  try {
    /*PYLADDER_SETUP*/
  } catch (\Throwable $pyladder_error) {
    Pyladder::write(dict['passed' => false, 'reason' => 'setup failed: '.Pyladder::reason($pyladder_error)]);
    return;
  }
  Pyladder::stage('loading', 'the answer did not load');
  Pyladder::parse((string)\file_get_contents(__DIR__.'/root/answer.hack'));
  $pyladder_before = \get_defined_functions()['user'];
  require_once __DIR__.'/root/answer.hack';
  Pyladder::stage('running', 'the program exited before the checks ran');
  if ($pyladder['scratch']) {
    Pyladder::write(dict['passed' => false, 'scratch_unavailable' => 'scratch runs are not available for Hack']);
    return;
  }
  $pyladder_entries = vec[];
  foreach (\get_defined_functions()['user'] as $pyladder_name) {
    if (!\in_array($pyladder_name, $pyladder_before, true)) {
      $pyladder_function = new \ReflectionFunction($pyladder_name);
      if (\array_key_exists('__EntryPoint', $pyladder_function->getAttributes())) {
        $pyladder_entries[] = $pyladder_function;
      }
    }
  }
  \ob_start();
  try {
    foreach ($pyladder_entries as $pyladder_entry) {
      $pyladder_entry->invoke();
    }
  } catch (\Throwable $pyladder_error) {
    Pyladder::$output = (string)\ob_get_clean();
    echo Pyladder::$output;
    Pyladder::write(dict['passed' => false, 'reason' => Pyladder::reason($pyladder_error)]);
    return;
  }
  Pyladder::$output = (string)\ob_get_clean();
  echo Pyladder::$output;
  Pyladder::stage('checking', 'the program exited while the checks ran');
  $pyladder_results = vec[];
  /*PYLADDER_CHECKS*/
  if ($pyladder_collect_all) {
    $pyladder_passed = true;
    foreach ($pyladder_results as $pyladder_result) {
      $pyladder_passed = $pyladder_passed && $pyladder_result['passed'];
    }
    Pyladder::write(dict['passed' => $pyladder_passed, 'results' => $pyladder_results]);
    return;
  }
  /*PYLADDER_TIMING*/
  Pyladder::write(dict['passed' => true]);
}
