# Vendored PHP libraries

Loaded by `../runner.php` with its own autoloader, so grading works offline and
without Composer. Nothing here is edited by hand; to upgrade, replace the folder
with the new release and update this table.

| Library | Version | License | Source | What is kept |
|---|---|---|---|---|
| nikic/php-parser | v5.10.0 (commit `7e27eae509c752b2650f0253b9e089694e3e02c9`) | BSD-3-Clause, `nikic/php-parser/LICENSE` | GitHub tarball of tag `v5.10.0`, sha256 `fbc5f882e739361c7ffe9a099394ededc7a93048e83d8db25f99de715a555ec2` | `lib/`, `LICENSE`, `composer.json` (no `bin/`, no README) |
| phpunit/phpunit | 13.4.8 (the phar) | BSD-3-Clause, `phpunit/LICENSE` (from tag `13.4.8`; each bundled library keeps its own licence inside the phar) | `https://phar.phpunit.de/phpunit-13.phar` (redirects to `phpunit-13.4.8.phar`), sha256 `260c6fb64aa6172a42f3b72e382441b8d80ed19d2e976bb7da0bed92c9deaaf0`; `gpg --verify` against `phpunit-13.4.8.phar.asc`: good signature from Sebastian Bergmann, key `D8406D0D82947747293778314AA394086372C20A` | `phpunit-13.4.8.phar`, `LICENSE` |

php-parser needs `ext-tokenizer` and `ext-json` (its `composer.json`; no `ctype_`
call in `lib/`). Homebrew's `php` compiles both in, so they load under the grader's `php -n` (no php.ini).
It is used only to read the structure of code that PHP's own `eval` has already
compiled; syntax errors always come from PHP.

PHPUnit runs as its own process (`../sandbox.py` `run_suite`, engine items E4
and E5), never inside `runner.php`; the phar's libraries are prefixed, so its
copy of php-parser cannot collide with the one above. Under the grader's
`php -n` it needs dom, mbstring, Phar, tokenizer, xml and xmlwriter, which
Homebrew's `php` compiles in.
