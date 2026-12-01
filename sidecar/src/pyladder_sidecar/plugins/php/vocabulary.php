<?php
// Regenerates vocabulary.json, the PHP names line_patterns keeps verbatim:
//   php -n src/pyladder_sidecar/plugins/php/vocabulary.php > src/pyladder_sidecar/plugins/php/vocabulary.json
// The vocabulary is closed on purpose: only the extensions a learner meets,
// not every extension this machine's php happens to have compiled in.
const EXTENSIONS = ['Core', 'standard', 'date', 'pcre', 'json', 'mbstring', 'ctype', 'random', 'SPL'];

$functions = [];
$classes = [];
foreach (EXTENSIONS as $extension) {
    $reflection = new ReflectionExtension($extension);
    $functions = array_merge($functions, array_keys($reflection->getFunctions()));
    $classes = array_merge($classes, $reflection->getClassNames());
}
$constants = [];
foreach (get_defined_constants(true) as $extension => $named) {
    if (in_array($extension, EXTENSIONS, true)) {
        $constants = array_merge($constants, array_keys($named));
    }
}
$functions = array_values(array_unique(array_map('strtolower', $functions)));
$classes = array_values(array_unique(array_map('strtolower', $classes)));
$constants = array_values(array_unique($constants));
sort($functions);
sort($classes);
sort($constants);
echo json_encode(
    ['php' => PHP_VERSION, 'extensions' => EXTENSIONS, 'functions' => $functions,
     'classes' => $classes, 'constants' => $constants],
    JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES
), "\n";
