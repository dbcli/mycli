Upcoming (TBD)
==============

Features
--------
* Read long procedures faster for `--batch` and `/source` when a custom delimiter is used.
* Rank completions faster on large schemas when using query history.


Bug Fixes
--------
* Name the first bad line of a config file with several, instead of "line None".
* Restore the pager setting even if explorer output fails.
* Accept IPv6 addresses for the jump host and the database host with `--ssh-jump`.
* Keep SSL off with `--ssl-mode=off` when the legacy `default_ssl_ca_path` is set.
* Use the `sql.*` colors from `~/.myclirc` in highlighted history search previews.
* Complete backticked names which contain spaces, replacing the whole unfinished name.
* Honor custom delimiters in shell redirections and Polars transforms.
* Honor `null_string` when switching from CSV, TSV or JSON Lines to vertical output.
* Stop batch input on `/source` and favorite query errors; keep them out of the checkpoint.
* Read redirected input as UTF-8, not in the encoding of the system.
* Let `--local-infile=false` override `default_local_infile = True` in `~/.myclirc`.
* Keep variables like `@end` and `@case` from splitting stored procedures incorrectly.
* Report invalid `default_local_infile`, `use_keyring`, and `expand_dsn_alias_env_vars` values in `~/.myclirc` cleanly instead of ignoring them or crashing.
* Refuse special commands with a terminator in `/source` files too, such as `quit\G`.


Documentation
--------
* Document limitations of the destructive query warning, which remains "best effort".


Internal
--------
* Add "Motivation" prompt to the pull request template.
* Add an "AI Policy" section to `CONTRIBUTING.md`.
* Update the `cli_helpers` dependency to v3.2.0.
* Move the expansion of favorite queries out of `sql_utils.py`.
* Add a security policy in `SECURITY.md`.
* Discourage agents from crediting themselves in `AGENTS.md`, syncing with `cli_helpers`.


v2.36.0 (2026/12/28)
==============

## Security Notice

After the SSL fixes in

 * https://github.com/dbcli/mycli/pull/2670
 * https://github.com/dbcli/mycli/pull/2671

all users are advised to upgrade.  Prior to these changes, SSL configuration
settings and CLI arguments could interact in unexpected ways, resulting in
scenarios such as mycli accepting any server certificate.


Features
--------
* Support `--warn-batch` confirmation on Windows.
* Show completions faster after long unbroken strings of text.
* Process comments and multiline strings faster in batch input and `/source`.
* Ask before running a favorite query with a destructive statement, as for typed SQL.
* Give an error when a favorite query runs another favorite query.
* Don't ask about destructive statements when only saving a favorite query.
* Complete file names faster in directories with many entries.
* Load table and column completions faster on databases with large schemas.
* Check for output redirection faster when SQL strings contain `$|` or `$>`.
* Accept quoted delimiters such as `DELIMITER "//"` in batch input and `/source` files.


Bug Fixes
--------
* Save, edit and delete favorites and DSN aliases with quoted names, or names such as `a=b`.
* Accept only one of `\G`, `\g` and `\x` after a statement, not `\G\x`.
* Keep binary output intact in `$| command $> file`, such as from `gzip`.
* Keep smart completion on or off as set with <kbd>F2</kbd> when completions are refreshed.
* Show the right version of MariaDB Enterprise Server at startup.
* Use the system CAs for `--ssl-verify-server-cert` when no CA is given.
* Accept `1` and `on` for `ssl_verify_server_cert` in a DSN, and reject unknown values.
* Reject an unknown `ssl_mode` in a DSN instead of connecting without SSL.
* Use `auto` when `default_ssl_mode` is unknown, and reject an unknown `default_ssl_verify_server_cert`.


Documentation
--------
* Add a page on SSL and on checking the certificate of the server.


Internal
--------
* Define the `\G`, `\g` and `\x` terminators in one place.


v2.35.0 (2026/12/26)
==============

Features
--------
* Complete only names of the current query in a `UNION`, and of a sub-select in `WHERE` too.
* Check long statements such as a multi-row `INSERT` for destructive commands much faster.
* Run SQL with many `DELIMITER` commands at the prompt or `--execute` without a long delay.
* Add a `tcp_fallback` option to stop instead of trying TCP/IP when the default socket fails.
* Check much faster whether a long query drops the current database.
* Suggest tables after `REFERENCES`, and only columns of `t` in `REFERENCES t (` or an index on `t`.
* Accept batch statements of up to 100,000 lines, and add `max_statement_lines` in `[batch]`.
* Check long `UPDATE` and `WITH` statements for destructive commands much faster.
* Run a multi-row `INSERT` at the prompt, in batch input and in `/source` without a long delay.
* Ability to apply `\G`, `\g` or `\x` after a statement inside a favorite query.


Bug Fixes
--------
* Continue startup with an error message when the log file cannot be opened.
* Don't add a blank line to the file in `$| command $> file`.
* Name the table of each statement in `sql-insert` and `sql-update` output.
* Run the right statements when SQL at the prompt or `--execute` has several `DELIMITER` commands.
* Connect over TCP/IP when the default socket fails, instead of trying the same socket again.
* Stop with an error when the socket given with `--socket` fails, like the vendor client.
* After a lost connection, don't repeat input which partly ran or was in a transaction.
* Accept several init-commands which end in a semicolon, instead of failing to connect.
* End a string at its closing quote after an escaped backslash, such as `'C:\\'`.
* Fix slow batch input and `/source` for long statements, such as dumps with one row per line.
* Allow repeated column names in `.|` transforms and `.>` saves, numbering the later ones.
* Complete keywords, tables and columns in the query of `/fs <name> <query>`.
* Complete DataFrame methods after `df[[...]]`, `df[0:2]` and `df[0]` in Polars transforms.
* Don't report shared favorites and DSNs as missing from `~/.myclirc` in `--checkup`.
* Run `USE db;` in `/source` files without `--special`, as in the output of `mysqldump --databases`.
* Keep `--logfile` and configured `audit_log` output out of `--checkpoint` files.
* Notice `USE db` after a comment or without a space, and send it even for the current database.
* Keep backslash-only commands from matching their unregistered slash names.
* Reject non-finite `--throttle` values before running statements in batch mode or `/source`.
* Show all result sets when a favorite query or `/watch` calls a stored procedure.
* Complete after a comment with a quote character in it, such as `-- don't`.
* Split statements like MySQL after a column named `begin`, a `GO` or an unclosed parenthesis.
* Show the output of `/system` and other special commands run from a favorite query.
* Open quoted file names with spaces in `\e`, and quote such names when completing them.
* Reject a negative or non-finite `/watch` interval before running the query.
* Don't delete unparsable lines and some lists from `~/.myclirc` on `/fs`, `/fd` or `/dsn save`.
* Accept a comment in `USE`, such as `USE db -- comment`.
* Keep a favorite query whole when it contains `'''`, such as in the SQL string `''''`.
* Honor `\G` and `\x` before a semicolon after a `.|` transform.
* Accept a comma in a DSN alias, such as in the password, without quoting the whole DSN.
* Open quoted file names with spaces in `tee` and `\o`, as in `/source` and `\e`.
* Keep the redirect format for `$>` and `$|` when `auto_vertical_output` is on.
* Save a favorite query which starts on the line after its name, as in `/fs name<Return>`.


Internal
--------
* Tell agents to prefer using `sqlglot` over `sqlparse`.
* Update `cli_helpers` dependency to v3.1.0.


v2.34.0 (2026/12/23)
==============

Features
--------
* Exit non-zero when `/source` cannot open or read its file under `--execute`.
* Complete columns after expressions with keywords, such as `id AS x,` or `type = 1 AND`.
* Suggest names after `IF EXISTS` and `IF NOT EXISTS`, `DROP SCHEMA` and `DROP PROCEDURE`.
* Suggest tables instead of users after `RENAME TABLE a TO` and `ALTER TABLE a RENAME TO`.
* Suggest columns in `ALTER TABLE` after `DROP`, `MODIFY`, `CHANGE`, `RENAME COLUMN` and `AFTER`.
* Suggest columns after `CASE`, `WHEN`, `THEN` and `ELSE`.
* Expand `~` in `system cd`, in `$| command $> file` and in plot file names.
* Accept case-insensitive `mysql` and `mysqlx` schemes in DSN URIs.
* Complete only the columns of `t` after `t.` in `ORDER BY`, `SET`, function calls and more.
* Complete databases after `SHOW TABLES FROM` or `IN`, and users after `REVOKE ... FROM`.


Bug Fixes
--------
* Keep completing quoted enum values after a space in `WHERE` and `HAVING` clauses.
* Expand `~` in legacy `default_ssl_ca_path` from `~/.myclirc`.
* Find shell redirects and offer Polars completions after MySQL escapes, backticks and `#` comments.
* Print an error instead of a traceback for a DSN URI with an invalid port or unclosed IPv6 bracket.
* Avoid crashes when trimming a footer or checking the width of empty formatter output.
* Don't split stored routines after a `REPEAT` loop in batch input, `/source` and `--execute`.
* Print an error instead of a traceback for a non-integer DSN `keepalive_ticks`, and ignore a blank one.
* Complete columns while the typed word is also a keyword, such as `type` after `WHERE`.
* Notice a drop of the current database when its name is also a keyword, such as `admin`.
* Fix `IndexError` in `DelimiterCommand.queries_iter()` after a `DELIMITER` change followed by a multi-statement block.
* Skip unreadable directories in path completion instead of raising `PermissionError`.
* Don't fail `--resume` with a statement mismatch on batch files that use `DELIMITER`.
* Keep a batch statement whole when it starts on a `USE db;` line and ends on a later line.
* Preserve quoted filenames and literal backslashes in `/source` completions.
* More leniently accept `/llm` text with an unmatched quote or apostrophe in the question.


Internal
--------
* Update `cli_helpers` dependency to v3.0.1.


v2.33.3 (2026/12/19)
==============

Bug Fixes
--------
* Expand `~` in the CA directory from a DSN `ssl_capath`.
* Restore DSN alias and option completion in Zsh when command is a shell builtin.
* Keep custom delimiters inside quoted text and comments in batch input.
* Emit no `sql-update` statements when every column is a key, instead of invalid SQL or an error.
* Count terminal columns when choosing vertical output for wide or combining characters.
* Don't page needlessly due to style escapes.
* Don't crash the destructive-statement check on input made only of comments.


Internal
--------
* Decrypt the login path file with `cryptography` and drop the `pycryptodomex` dependency.
* Direct agents to append changelog entries, rather than prepending them.


v2.33.2 (2026/12/12)
==============

Bug Fixes
--------
* Scope completions to the current statement when a word is partially typed after a semicolon.
* Accept a bare filename, such as `mycli.log`, for the history and log files.
* Suggest columns after `GROUP BY`, as after `ORDER BY`.
* Keep column completions scoped to table aliases after chained `JOIN` variants.
* Suggest columns after `ASC,` or `DESC,` in an `ORDER BY` list.
* Fix invalid SQL export of empty binary values and of empty results with `sql-insert`.
* Suggest the target table's columns after `ON DUPLICATE KEY UPDATE`.
* Suggest columns after `PARTITION BY` in a window specification, as after `ORDER BY`.
* Match NULL key values with `IS NULL` in the `WHERE` clause of `sql-update` output.
* Complete native Windows paths and mixed separators in `/source` filenames.
* Keep quoted semicolons inside multiline statements in batch input.
* Expand `~` in the filename given to `\e` and `/edit`.
* Keep real table names in SQL export when a query uses a `WITH` clause.
* Accept quoted `/source --throttle` values on Windows.
* Honor default_ssl_ca, capath, cert, key, cipher, and verify in myclirc.


Internal
--------
* Update `wcwidth` dependency to v0.9.6.
* Update `cryptography` dependency to v51.0.1.


v2.33.1 (2026/12/09)
==============

Bug Fixes
--------
* Reject favorite query names containing a semicolon in `/fs`.
* Run `init_command` on the completion refresh and schema prefetch connections.
* Fix a startup crash when `~/.myclirc` sets an output format such as `sql-insert`.
* Keep an existing Parquet file intact when a `.>` save fails partway through.
* Keep `~/.myclirc` intact when saving a favorite query or DSN alias fails partway through.
* Don't stringify numeric values in JSONL output formats.
* Keep `/system` output when a successful command also writes to stderr.


Documentation
--------
* Use a current OpenAI model in the `/llm models default` example.


Internal
--------
* Update `cli_helpers` dependency to v2.15.7.
* Update `rapidfuzz` dependency to v3.14.7.
* Update `ruff` dev dependency to v0.17.6.
* Improve test coverage for `packages/dataframes/transform.py`.


v2.33.0 (2026/12/05)
==============

Features
--------
* Create explicit schemas for Polars dataframes, handling invalid dates and other edge cases.


Bug Fixes
--------
* Display `DATE` and `TIME` scalars returned by `.|` transforms.
* Stop truncating `/llm` table schemas at MySQL's `group_concat_max_len`.
* Allow backslash-escaped apostrophes in REPL queries with Polars transforms.
* Refresh `/llm` schema and sample data when completions are refreshed, such as after DDL.


Documentation
--------
* Note transform limitations when the result contains invalid dates.


Internal
--------
* Improve test coverage for the `/delimiter` special command.
* Update `llm` optional dependency to v0.38.
* Update `polars` optional dependency to v2.2.0.
* Update `pycryptodomex` dependency to v3.24.2.
* Update `sqlglot`/`sqlglotc` dependencies to v30.35.0.
* Update `wcwidth` dependency to v0.9.5.


v2.32.3 (2026/12/02)
==============

Bug Fixes
--------
* Infer Polars column types from all rows before transforms.
* Read a `#` comment with no space after the `#` as a comment, as MySQL does.
* End a statement at `\G` or `\g` in `--batch`, stdin and `source` scripts, and apply its output mode to that statement only.


Documentation
--------
* Spellcheck markdown files and `~/.myclirc` commentary.


Internal
--------
* Update `cli_helpers` dependency to v2.15.6.


v2.32.2 (2026/11/28)
==============

Bug Fixes
--------
* Respect the LLM sample size limit when truncating short fields.
* Give the destructive warning for a `DELETE` or `UPDATE` that starts with a `WITH` clause.
* Ignore a UTF-8 byte order mark at the start of a `--batch` or `/source` file.
* Replace undecodable bytes in `/pipe_once` command output.
* Allow `quit;`, `exit;` and `\q;` in expired-password sandbox mode.


Internal
--------
* Remove temporary `pyyaml` dependency pin.


v2.32.1 (2026/11/25)
==============

Bug Fixes
--------
* Improve methods for escaping names.
* Read the output of the Vault executable as UTF-8.
* Don't treat a backticked name with an escaped backtick at either end as unclosed.
* Keep a zero `keepalive_ticks` in `/dsn show --more` and `/dsn save --more` output.
* Read statements inside `/*! ... */` executable comments as code, not as plain comments.
* Accept a custom delimiter containing a semicolon, such as `DELIMITER ;;`, and strip quotes from a quoted delimiter.
* On Windows, drop the quotes around `/system` arguments, so `/system cd "my dir"` works.
* Keep text in LLM sample data when only `prompt_section_truncate` is set, and still cap it.


Internal
--------
* Upgrade `cli_helpers` dependency to v2.15.5.
* Upgrade `pyyaml` dependency to v6.0.4.


v2.32.0 (2026/11/21)
==============

Features
--------
* Make `under_words` completions method more lenient.


Bug Fixes
--------
* Don't crash `/system` and `\!` on command output that isn't valid in the locale encoding; undecodable bytes are replaced.
* Substitute favorite query parameters `$10` and above instead of replacing them as `$1` followed by a digit.
* Write the mycli log file as UTF-8 instead of the locale encoding, so non-ASCII queries and data no longer raise `UnicodeEncodeError`.
* Backtick-quote table and column names in `sql-insert` and `sql-update` output.


Documentation
--------
* Add guidance on changelog entry length.


v2.31.1 (2026/11/18)
==============

Bug Fixes
--------
* Refresh completions after `CREATE`, `ALTER`, `DROP` or `RENAME` statements that start with a SQL comment.
* Reset completions after `USE`, `\u`, `\r` or `connect` statements that start with a SQL comment.
* Don't flag a single-table `UPDATE` with a `WHERE` clause as destructive when it starts with a `/* ... */` comment.
* Read the password file and the contributors, sponsors and tips files as UTF-8 instead of the locale encoding.
* Percent-encode slashes in DSN usernames so aliases shown and saved by `/dsn` preserve the user and connection details when reused.


Internal
--------
* Improve test coverage for `batch_utils.py`.
* Update `setuptools` llm dependency to v84.2.1.
* Update `tox` dev dependency to v4.67.13.
* Update `virtualenv` dev dependency to v21.14.9.
* Update `filelock` dev dependency to v4.2.1.


v2.31.0 (2026/11/14)
==============

Features
--------
* Bracket IPv6 literals in prompt strings.


Bug Fixes
--------
* Read `/source` files and the `\e` editor file as UTF-8 instead of the locale encoding, so non-ASCII SQL no longer fails or is mis-decoded under non-UTF-8 locales.
* Open the audit log and the `\T`/`\o` output files as UTF-8, so non-ASCII output no longer fails under non-UTF-8 locales.
* Bracket IPv6 hosts in the DSN shown and saved by `\dsn`, so a saved alias for `::1` can be used to connect again.
* Support `DELIMITER` in batch input (`mycli < file.sql`, `--batch`), so dumps with triggers or routines restore.
* Read `--batch` files and read and write `--checkpoint` files as UTF-8, fixing `--resume` and non-ASCII batch files on Windows.
* Terminate `use`, `source`, `\u` and `\.` at newline in batch input, as the vendor client does.


v2.30.4 (2026/11/12)
==============

Bug Fixes
--------
* Decode percent-encoded database names in DSN URIs, including aliases with environment variable expansion enabled.


Internal
--------
* Improve test coverage for `packages/special_commands/main.py`.
* Improve test coverage for `packages/special_commands/io_commands.py`.
* Improve test coverage for `packages/execution/sql_execute.py`.
* Improve test coverage for `packages/tabular_output/sql_format.py`.
* Update `pymysql` dependency to v1.2.4.
* Update `sqlparse` dependency to v0.6.1.
* Update `llm` dependency to v0.37.1.
* Update `pip` dependency to v26.3.
* Update `coverage` dev dependency to v7.17.2.
* Update `mypy` dev dependency to v2.4.1.


v2.30.3 (2026/11/05)
==============

Internal
--------
* Update `wcwidth` dependency to v0.9.4.
* Update `sqlglot` dependency to v30.25.0.
* Update `coverage` dev dependency to v7.17.0.
* Update `tox` dev dependency to v4.67.1.
* Update `ruff` dev dependency to v0.17.3.
* Update WSL Linux in CI to Ubuntu 26.04.
* Update `polars` dependency to v2.1.0.
* Update `pytest` dev dependency to v9.2.0.


v2.30.2 (2026/10/28)
==============

Bug Fixes
--------
* Read and write the package `myclirc` as UTF-8, fixing a startup crash on non-UTF-8 locales such as Japanese Windows.
* Keep checking later statements for the destructive warning after a single-table `UPDATE ... WHERE`.


Internal
--------
* Update `cli_helpers` to v2.15.3.


v2.30.1 (2026/10/24)
==============

Internal
--------
* Update `pycryptodomex` to v3.24.1.
* Update `pip` LLM dependency to v26.2.2.


v2.30.0 (2026/10/17)
==============

Features
--------
* Populate history file in Docker with examples.
* Faster dynamic completions via faster `--list-dsn`.


Bug Fixes
--------
* Show the username in the Docker prompt.
* Show the username in the prompt if a default user was used.


Documentation
--------
* Dataframe transforms are no longer experimental.
* Update key bindings doc.


Internal
--------
* Update `cli_helpers` to v2.15.2, improving vertical output.
* Update `ruff` to v0.17.0.
* Complete moving `MyCli` to `client.py`.


v2.29.6 (2026/10/15)
==============

Bug Fixes
--------
* Add `less` to Docker image.


v2.29.5 (2026/10/15)
==============

Internal
--------
* Lazy import compatibility with `ruff` v0.17.0.
* Upgrade `pycryptodomex` to v3.24.0.
* Upgrade `cryptography` to v50.0.2.
* Pin `markupsafe` to v3.0.4.
* Upgrade `wcwidth` to v0.9.2.
* Remove temporary dependency settings in `pyproject.toml`.
* Upgrade `sqlglot` to v30.23.0.
* Add Python 3.15 to CI.
* Switch to Python 3.15 by default in CI.
* Switch to Python 3.15 in Dockerfile.
* Upgrade `mypy` to v2.4.0.
* Upgrade `tox` to v4.64.9.
* Upgrade `coverage` to v7.16.2.
* Upgrade `pdbpp` to v0.12.1.


v2.29.4 (2026/10/11)
==============

Internal
--------
* Update `ubuntu-latest` to Ubuntu 26 in CI.


v2.29.3 (2026/10/11)
==============

Internal
--------
* Improve `publish.yml` workflow dependencies.


v2.29.2 (2026/10/11)
==============

Internal
--------
* Move typecheck and lint CI to composite GitHub Actions.


v2.29.1 (2026/10/10)
==============

Internal
--------
* Pin tox's ruff version to match `dev` dependency group.


v2.29.0 (2026/10/10)
==============

Features
--------
* Add "redirecting" query state for shell-style redirects, `/once`, or `/pipe_once`.


Bug Fixes
--------
* Fix exceptions when interrupting "streaming" unbuffered queries.
* Fix exceptions when interrupting "executing" unbuffered queries.
* Don't try to kill a remote thread when a query is already in the "rendering" state.
* Don't try to kill a remote thread when a query is already in the "transforming" state.
* Don't try to kill a remote thread when a query is already in the "redirecting" state.


Documentation
--------
* Refine several items in the helpdoc.


Internal
--------
* Fix typo in class name `LimitedQuotePreservingConfigObj`.
* Update `polars` to v2.0.0.
* Update `altair` to v6.3.0.


v2.28.2 (2026/10/07)
==============

Bug Fixes
--------
* Let the `beep_after_seconds` slow query alert happen before paged output.
* Allow comma-containing favorite queries in `~/.myclirc`.
* Allow comma-containing init-commands in `~/.myclirc`.


Internal
--------
* `pyproject.toml` readability tweak.
* Force some transitive dependency updates, to pass `uv audit`.
* No-op updates to pinned dependencies.
* Upgrade `yaspin` dependency to v3.5.1.
* Upgrade `wcwidth` dependency to v0.9.1, which includes a C11 core.
* Upgrade `setuptools` optional dependency to v84.x.x.
* Pin `prompt_toolkit` dependency to v3.0.53.


v2.28.1 (2026/10/03)
==============

Documentation
--------
* Align all uses of one-line app description with `README.md`.


Internal
--------
* Add Python 3.15 trove classifier.
* Move Polars files to `dataframes` package directory.
* Move various utility files to a `utils` directory.
* Move various completion files to a `completion` directory.
* Move `fzf.py` inside a package directory.
* Move `hybrid_redirection.py` inside a package directory.
* Move `sql_result.py` inside a package directory.
* Rename `special` package to `special_commands`.
* Move various integrations to an `integrations` directory.
* Move various `prompt_toolkit` extensions to the `ptoolkit` directory.
* Rename the `ptoolkit` package to `prompt_toolkit`.
* Move `mycli_lexer.py` to a `pygments` package directory.
* Move `password_sources.py` to a `credentials` package directory.
* Create an `execution` package directory for `sql_execute.py` and `background_runner.py`.
* Add `.txt` to text files without file extensions.
* Move `test` directory to `mycli_test`.
* Ignore recent refactoring move commits in `git-blame`.
* Recast `cli_is_multiline()` as `repl_is_multiline()`.
* Align some imports and variable names to match filename moves.


v2.28.0 (2026/10/02)
==============

Features
--------
* Add "streaming" query state when `--unbuffered` is in effect.


Bug Fixes
--------
* Correct row counts when `--unbuffered` is in effect.
* Don't let `--unbuffered` override the state-update interval.
* Fix a brief blankout of query state feedback on large results.
* Note that `sqlglotc` is optional for performance in `--checkup`.
* Make imports less lazy, to load special commands under Python 3.15.


Documentation
--------
* Add `doc/known_bugs.md` for known bugs and limitations.
* Add `doc/cookbook.md` for recipes on how to use mycli.


Internal
--------
* Replace `pyfzf` dependency with internal implementation.
* Use the `uv` outside of the `tox` environment when testing.
* Use forward-slash forms of special commands in the behave test suite.
* Use forward-slash forms of special commands in the pytest test suite.
* Add a `tox` typecheck command.
* Add a typecheck step to the `publish.yml` workflow.


v2.27.0 (2026/09/29)
==============

Features
--------
* Show query state and timings while waiting.
* Allow composing trailing shell redirections with `.|` transforms.


Bug Fixes
--------
* Don't treat `-o` as a flag after `$>` redirects.
* Timed-out shell pipelines no longer report success.


v2.26.0 (2026/09/26)
==============

Features
--------
* Remove support for Python 3.10.
* Exit faster when using a Boundary tunnel.
* Add <kbd>C-o</kbd> <kbd>u</kbd> keybindings to insert literal Unix timestamps.
* Ability to complete partial enum values.


Documentation
--------
* Clarify the license of the test database.
* Add PyPi badge to `README.md`.
* Update `CONTRIBUTING.md` with release flow.
* Unset `PYTHONPATH` in `AGENTS.md` command suggestions.


Internal
--------
* Major dependency update to `PyMySQL` v1.2.3, changing SSL and ping defaults.


v2.25.3 (2026/09/19)
==============

Documentation
--------
* Add "try without installing" instructions to `README.md`.
* General `README.md` refinements.
* Convert remaining RST files to Markdown.
* Formatting in `AGENTS.md`.
* Revise transforms document to use employee sample database.


Internal
--------
* Naming and commentary in GitHub Actions.
* Build ARM Docker image in CI.
* Remove Python 3.10 from CI test matrix.
* Restore provenance/sbom to Docker image action.


v2.25.2 (2026/09/16)
==============

Internal
--------
* Remove provenance/sbom from Docker image action.


v2.25.1 (2026/09/16)
==============

Internal
--------
* Add Docker image annotations.


v2.25.0 (2026/09/16)
==============

Features
--------
* Publish multi-architecture Docker images.


v2.24.5 (2026/09/16)
==============

Bug Fixes
--------
* New macOS keyring entries no longer automatically trust Python.


Documentation
--------
* Update features bullets in `README.md`.


Internal
--------
* Naming and commentary in `publish.yml` workflow.
* Build Docker image as part of regular CI tests.
* One week cooldown for dependabot.


v2.24.4 (2026/09/12)
==============

Bug Fixes
--------
* Remove artifact attestations from ghcr.io images, fixing package examples.


Internal
--------
* Remove `continue-on-error` from release tests.


v2.24.3 (2026/09/12)
==============

Bug Fixes
--------
* Remove explicit `subject-digest` from ghcr.io publish action.


v2.24.2 (2026/09/12)
==============

Bug Fixes
--------
* Revert `docker` output-type on ghcr.io images.
* Set `artifact-metadata: write` in `publish.yml`.


v2.24.1 (2026/09/12)
==============

Bug Fixes
--------
* Omitted completion-candidate methods are no longer applied at all.
* Set `docker` output-type on ghcr.io images.


v2.24.0 (2026/09/12)
==============

Features
--------
* Preserve the query as metadata when saving to Parquet with `.>`.
* Make completion candidate match order configurable.
* Make approximate-matching completion thresholds configurable.
* Make regex matching completion thresholds configurable.
* Make completion-candidate sorting tiebreaker configurable.
* Add a `\b` prompt format string to show transaction status.


v2.23.0 (2026/09/09)
==============

Features
--------
* Include a MariaDB server and example data in the Docker image.


Bug Fixes
--------
* Tokenize leading `/` and `\` as symbol names for better highlighting.


Documentation
--------
* Add `--pull=always` to documented `docker run` command.


v2.22.0 (2026/09/09)
==============

Features
--------
* Add completion on leading-abbreviated pathname elements.
* Add port-forwarding into a Kubernetes cluster with `--kubectl-resource`.


v2.21.1 (2026/09/07)
==============

Documentation
--------
* Show `docker run` example for ghcr.io in `README.md`.


v2.21.0 (2026/09/07)
==============

Features
--------
* Allow `/tee` and `/once` to complete on any file extension.
* Publish an image to ghcr.io on release.


Bug Fixes
--------
* Raise Boundary tunnel stabilization pause to 0.2 sec.
* Fix pathname completions not descending into directories.
* Fix pathname completions ignoring `~/` and `/` initial directories.


Documentation
--------
* Add some links to `README.md` and format compatible servers with bullets.
* Squeeze inline `/help` table width down to 110 characters.


Internal
---------
* Fix the zsh completion test harness when `PREFIX` is exported.
* Update `AGENTS.md` with latest files and descriptions.


v2.20.0 (2026/09/05)
==============

Features
--------
* Add a `/source --throttle` option to pause between sourced statements.


Bug Fixes
--------
* Allow shell-style redirects with `/source` when the filename is unquoted.


Documentation
--------
* Badge color nit in `README.md`.
* Add a `/source --help` option.


Internal
---------
* Upgrade `cryptography` dependency to v50.0.1.
* Upgrade `rapidfuzz` dependency to v3.14.5.
* Upgrade `ruff` dev dependency to v0.16.5.
* Upgrade `coverage` dev dependency to v7.15.4.
* Upgrade `pytest-cov` dev dependency to v7.1.0.
* Upgrade `wcwidth` dependency to v0.8.3.
* Use `argparse` to process arguments to `/source`.


v2.19.0 (2026/09/02)
==============

Features
--------
* Add `/ping` special command.
* Hide timings after `/system clear`.


Documentation
--------
* Minor edits to `README.md`.
* Add `/system` special cases to TIPS.


Internal
---------
* Upgrade `polars` dependency to v1.44.1.
* Upgrade `sqlparse` dependency to v0.6.0.
* Upgrade optional `pip` dependency to v26.2.1.
* Use cache and turn off distro update for WSL tests in CI.
* Upgrade `click` dependency to v8.5.0.


v2.18.5 (2026/08/31)
==============

Bug Fixes
--------
* Fix incomplete release of Boundary tunnels from beta.


Internal
---------
* Upgrade `sqlglot` to v30.17.0.
* Remove `pyproject.toml` llm library cooldown policy exceptions.
* Upgrade `polars` to v1.43.2.


v2.18.4 (2026/08/29)
==============

Documentation
--------
* Add 10px rounded corners to animated `main.gif`.


v2.18.3 (2026/08/29)
==============

Documentation
--------
* Iterate on `README.md` appearance on PyPi.


v2.18.2 (2026/08/29)
==============

Documentation
--------
* Iterate on `README.md` appearance on PyPi.


v2.18.1 (2026/08/29)
==============

Documentation
--------
* Add line break between `README.md` screenshots.


v2.18.0 (2026/08/29)
==============

Features
--------
* Promote Boundary tunnel feature out of beta.


Bug Fixes
--------
* Default split-line prompt was missing trailing space.


Documentation
---------
* Modernize `README.md` screenshots.


v2.17.0 (2026/08/25)
==============

Features
--------
* Sort completion candidates by frecency from history.
* Add help snippets in special /command completions.
* Add completions on Polars methods in dataframe transforms.


Internal
---------
* Upgrade `pygments` to v2.21.0, removing hacks for `set*` identifiers.
* Upgrade `llm` dependency to v3.33, removing pin for `openai`.
* Remove `pygments` cooldown exception as no longer needed.
* Upgrade `mypy` dev dependency to v2.3.1.
* Upgrade `ruff` dev dependency to v0.16.3.


v2.16.0 (2026/08/22)
==============

Features
---------
* Advertise beta `--boundary-id` option in helpdoc and completions.
* Add `/source --special` to allow executing some special commands.
* Add `/source --show` to display each query before executing it.
* Add `/source --page` to display all output in one pager session.


Bug Fixes
---------
* Show CLI error on invalid `--execute` containing `/source`.
* Require `/source` filenames containing spaces to be quoted.


v2.15.0 (2026/08/20)
==============

Features
---------
* Add alternative interface `/favorite` for favorite queries.
* Add `/dsn edit` subcommand to edit an existing DSN.


Bug Fixes
---------
* Lower Boundary tunnel stabilization pause to 0.15 sec.


Documentation
---------
* TIPS: `/favorite run` composes with the `\G` and `\x` terminators.


v2.14.0 (2026/08/15)
==============

Features
---------
* Revert modal cursor shapes in vi edit mode.


v2.13.2 (2026/08/12)
==============

Bugfixes
---------
* Avoid an exception when exiting while completions are being refreshed.
* Avoid a completions exception when changing to a nonexistent database.


Documentation
---------
* Shorten/clarify `pyproject.toml` project description.


Internal
---------
* Fix CI by pinning the `openai` library to v2.48.0.


v2.13.1 (2026/08/11)
==============

Bugfixes
---------
* Pause before connecting over Boundary tunnels, to avoid SSL errors.


v2.13.0 (2026/08/11)
==============

Features
---------
* Add beta support for HashiCorp Boundary tunnels.


Documentation
---------
* Harmonize GitHub description and `pyproject.toml` description.


Internal
---------
* Remove CRLF line endings from fixture data.


v2.12.0 (2026/08/08)
==============

Breaking Changes
---------
* `/source` scripts can no longer contain special /commands, but only SQL.


Features
---------
* Allow reading DSN aliases from a shared configuration file.
* Add a `/config` command to inspect configuration values from the REPL.


Bugfixes
---------
* Downgrade `click` to v8.3.3, since v8.4.2 broke the pager on Windows.
* Don't read `/source` targets entirely into memory.
* Continue with a `/source` script after declining a destructive query.


Documentation
---------
* Make all links in `README.md` absolute, so that they don't break on PyPi.


Internal
---------
* Tiny change to quoting in `client_commands.py`.


v2.11.0 (2026/08/07)
==============

Features
---------
* Always clean favorite queries on save and fetch.
* Give a clearer message on a Vault connection if the user is not logged in.
* Promote Vault integration out of beta status.
* Allow reading favorite queries from a shared configuration file.


Bugfixes
---------
* Call `setsid()` to keep SSH tunnels from receiving Ctrl-C interrupts.


Documentation
---------
* Document double-return requirement after `/fs` in multi-line mode.


Internal
---------
* Fix flaky `watch` test for CI.


v2.10.0 (2026/08/05)
==============

Features
---------
* Let favorite queries use Jinja templates, allowing optional arguments.


Bugfixes
---------
* Don't allow saving favorite queries to rewrite comments in `~/.myclirc`.
* Don't allow saving favorite queries to rewrite quoting in `~/.myclirc`.
* Don't allow saving named DSNs to rewrite comments in `~/.myclirc`.
* Don't allow saving named DSNs to rewrite quoting in `~/.myclirc`.


Documentation
---------
* Document shell completions in `README.md`.
* Fix table alignment in favorite-queries example.
* Remove redundant Homebrew dependency in `README.md`


Internal
---------
* Typing fixes for `prompt-toolkit`.
* Update `cryptography` to v50.0.0.


v2.9.0 (2026/08/01)
==============

Features
---------
* Improve filename completions for zsh.
* Improve acceptance of a literal DSN or alias as a positional argument.
* Improve acceptance of a literal DSN or alias as a `--database` argument.
* Add bash completions which can complete DSN aliases.
* Add fish completions which can complete DSN aliases.
* Support Python 3.15 lazy imports for startup performance.
* Add a `--completions` argument to emit a shell completion script.
* Ability to set the `prompt` value as a DSN query parameter.
* Add `--more` option to some `/dsn` subcommands, showing more DSN query parameters.
* Let `/prompt` with no arguments display the current prompt format string.
* Allow the `/prompt` argument to be quoted.


Bugfixes
---------
* Disallow DSN aliases starting with `-`, because of ambiguity.


Documentation
---------
* Add license badge to `README.md`.
* Center images in `README.md`.


v2.8.0 (2026/07/31)
==============

Features
---------
* Render tab literals as four spaces in the REPL.
* Let cursor shape respond to vi modes: _eg_ bar for insert mode.
* Add zsh completions which can complete DSN aliases.


Internal
---------
* Add Trove classifiers for PyPi.
* Don't let behave tests refer to real home-directory resources.


v2.7.0 (2026/07/25)
==============

Features
---------
* Show purpose in tabular `--checkup` output.
* Add optional dependencies to `--checkup`.
* Improve completions for `/command`s.
* Highlight indexed columns in completions with a suffix and/or a text style.


Bugfixes
---------
* Ignoring `min_completion_trigger` only applies to first token after `/`.


Documentation
---------
* Add `.|` and `.>` to TIPS.


Internal
---------
* Update `cli_helpers` dependency to v2.15.1
* Update `click` to v8.4.2
* Update `cryptography` to v49.0.0
* Update `pygments` to v2.20.0
* Update `llm` to v0.31.1
* Update `setuptools` to v83.x
* Update `pip` to v26.1.2
* Update `pytest` to v9.1.1
* Add dependency cooldown period
* Exclude `cli_helpers` and `openai` from cooldown
* Update `sqlglot`/`sqlglotc` to v30.12.0
* Update `wcwidth` to v0.8.2
* Remove duplication in dev dependencies.
* Update `mypy` to v2.3.0.


v2.6.1 (2026/07/24)
==============

Features
---------
* Subcommand completions for the `/dsn` command.
* Allow file target of `$>` redirection to be quoted.
* Display of inline plots returned from `.|` operations.
* Don't attempt inline plots in the Windows console.
* Save plots, like parquets, with the `.>` operator.
* Display many native Python types returned from `.|` operations.


Bug Fixes
---------
* Keep Vault username and password fields from being confused.
* Allow `\g` to terminate `.>` expressions.


Documentation
---------
* `README.md` formatting.


Internal
---------
* Sync test myclirc file closer to package myclirc file.


v2.5.1 (2026/07/22)
==============

Documentation
---------
* Attempt to make `README.md` images display on PyPi.


v2.5.0 (2026/07/22)
==============

Features
---------
* Configurable sources of credentials to save to the keyring.
* Trailing operator `.|` to transform query results as dataframes.
* Trailing operator `.>` to save query results as parquet files.


Internal
---------
* Don't modify checked-in `test/myclirc` in the behave test suite.


v2.4.0 (2026/07/18)
==============

Features
---------
* Make password sources and precedence configurable.
* Ability to deselect fallback interactive password prompt.
* Add `\e` prompt/toolbar format string for edit mode.


Bug Fixes
---------
* Don't create `~/.myclirc` if the user adopted the XDG layout for myclirc.


Internal
---------
* Make flaky `/watch` test even more lenient for CI.
* Add missing file to `AGENTS.md` project layout.


v2.3.0 (2026/07/16)
==============

Features
---------
* Set minimum times for transient toolbar messages.
* `editor_command` entry in `~/.myclirc` which overrides environment.
* Experimental: let Vault properties be set in DSNs.
* Add a `\x` special command to send output to an explorer rather than a pager.


Documentation
---------
* Spellcheck myclirc commentary.
* Better ordering for `/help` table.


v2.2.0 (2026/07/11)
==============

Breaking Changes
---------
* `ssl` is no longer supported as a DSN parameter.  Use `ssl_mode` instead.


Features
---------
* Configurable tunnel method for `--ssh-jump`, making UDS usually default.
* Add `--ssh-options` CLI argument to pass extra options with `--ssh-jump`.
* Make `ssh_jump` a DSN query parameter.
* Warn on unknown DSN query parameters.
* Experimental: reading credentials from Vault using the `vault kv get` CLI.


Bug Fixes
---------
* Allow `/dsn` command to show correct values with `--ssh-jump`.


Documentation
---------
* Add `--ssh-jump` to TIPS.
* Better document `/dsn show`.
* Improve `ssh_options` commentary.


Internal
---------
* Make flaky `/watch` test more lenient for CI.
* Tweak `AGENTS.md` project structure.


v2.1.1 (2026/07/08)
==============

Breaking Changes
---------
* Remove undocumented support for `tcp://` and `socket://` DSNs.


Features
---------
* Add `--ssh-jump` CLI argument, restoring SSH jump functionality.
* Add a `/dsn` command to manage persisted DSN aliases.
* Add `auto` option to ignore keyring when inside an SSH session.


Documentation
---------
* Fix a typo in myclirc commentary.
* Advertise forward-slash command forms in more places.


v2.0.0 (2026/07/03)
==============

Breaking Changes
---------
* Change default table format to `mysql_unicode`.
* Remove support for deprecated environment variable `$DSN`.
* Remove support for deprecated environment variable `$MYSQL_UNIX_PORT`.
* Remove support for `--ssl/--no-ssl` CLI arguments in favor of `--ssl-mode`.
* Remove support for deprecated SSH jump functionality.
* Remove support for `my.cnf` vendor MySQL option files.
* Remove support for `.myclirc` files in the current working directory.
* Make `--batch` and `--execute` non-interactive by default.
* Migrate `default_character_set` out of the `[main]` section of `~/.myclirc`.
* Migrate `ssl_mode` out of the `[main]` section of `~/.myclirc`.
* Limit `--password` without an argument to the final position.


Features
---------
* Add `--warn-batch` flag, which is off by default.
* Add `/help` prompt to initial toolbar help.
* Advertise forward-slash `/command` forms in `/help` output.
* Override `min_completion_trigger` for the `/command` form.
* Accept DSN schemes with `+` sign.


Bug Fixes
---------
* Ensure that `--batch` and `--logfile` files are distinct.
* Allow passwords defined at the CLI to start with dash.


Documentation
---------
* Show section when recommending `default_character_set` setting.
* Prefer forward-slash /command forms in TIPS.
* Prefer forward-slash /command forms in markdown documentation.
* Update README.md, especially for installation instructions.
* Always show Apache Doris in vendor lists.
* README.md banner regarding breaking changes.


Internal
---------
* Improve test coverage for DSN variable expansion.
* Test on all platforms in the Publish GitHub Action.
* Remove unused support for writing `.mylogin.cnf` files.
* Prefer `os.path.samefile()` for checkpoint distinctness test.


v1.76.0 (2026/06/20)
==============

Features
---------
* Optionally expand whole `${VAR}` values in DSN aliases.


v1.75.0 (2026/06/20)
==============

Features
---------
* Silently accept forward slash to introduce special commands.
* `--progress` spinners for setup steps in `--batch` mode.


Internal
--------
* Add test coverage for `client_commands.py`.
* Add test coverage for `client_connection.py`.
* Add test coverage for `cli_runner.py`.
* Remove Codex PR Review action, which stopped working.


v1.74.1 (2026/06/18)
==============

Bug Fixes
---------
* Ensure that `--batch` and `--checkpoint` files are distinct.
* Fix crash from completions after `USE` starts a background refresh (#1933).


Internal
--------
* Improve test coverage for `completion_refresher.py`.
* Add test coverage for `client_query.py`.
* Improve test coverage for `output.py`.
* Add test coverage for `special/__init__.py`.
* Add Apache Doris tests to `sqlexecute.py`.
* Improve test coverage for `main.py`.
* Add test coverage for `client.py`.


v1.74.0 (2026/06/06)
==============

Features
--------
* Detect Apache Doris and display its real version.


Bug Fixes
---------
* Fix Emacs-mode Alt-key bindings while completions are open.
* Keep identifiers that start with `set` highlighted as names.
* Fix version display for MySQL distributions that return a plain `X.Y.Z`.
* Speed up startup by skipping LLM imports when `MYCLI_LLM_OFF` is set.


Internal
---------
* Factor `main.py` into several files using mixins.
* Move CLI argument handling back to `main.py`.
* Clean up needless imports in `main.py`.
* Update Python versions used in CI.
* Add CI on macOS.
* Add limited CI on Windows.
* Add limited CI on Windows WSL.
* Skip flaky external-editor test in CI.


v1.73.1 (2026/05/29)
==============

Bug Fixes
---------
* Update `sqlglot` to v30.8.0 to fix `build_formatted_string` error.


v1.73.0 (2026/05/27)
==============

Features
---------
* Update `cli_helpers` to v2.15.0 for `mysql_heavy` table format.
* Add `sqlglot` and `pygments` to `--checkup` output.


Bug Fixes
---------
* Respect `history_file` setting in the `[main]` section of `~/.myclirc`.
* Adapt test suite to pygments v2.20.0.


Documentation
---------
* Add support for other MySQL wire-compatible databases to `README.md`.


Internal
---------
* Factor `app_state.py`, `cli_args.py`, and `output.py` out of `main.py`.


v1.72.1 (2026/05/11)
==============

Bug Fixes
---------
* Update `sqlglot` to v30.7.0 to fix has_bit_strings error.


v1.72.0 (2026/05/08)
==============

Features
---------
* Allow styling prompts with HTML-like tags.


Bug Fixes
---------
* Gracefully fail on background completion-refresh connection issues.


Documentation
---------
* Document the `\g` special command to send a query.


Internal
---------
* Independent case-sensitivity for special-command aliases.


v1.71.0 (2026/05/01)
==============

Features
---------
* Add more output to the `status` command.
* Respond to `help <term>` on builtin special commands.


Documentation
---------
* Give example for ANSI prompt colors in `~/.myclirc`.
* Fix typos in `TIPS` file.
* Lightly reorganize `AUTHORS` file.


Internal
---------
* Remove unused fixture data.
* More test coverage for completion prefetch.
* More test coverage for `--resume`.
* Upgrade `cli_helpers` dependency to v2.14.0.
* Require `prompt_toolkit>=3.0.41`.


v1.70.0 (2026/04/24)
==============

Features
---------
* Add option to prefetch completion metadata for some or all schemas.
* Save fetched completion metadata when switching schemas.


v1.69.0 (2026/04/20)
==============

Features
---------
* Remove undocumented `%mycli` Jupyter magic.
* Add `--quiet` option, and let `--verbose` be given multiple times.
* Add `--resume` to replay `--checkpoint` files with `--batch`.


Bug Fixes
---------
* Make LLM timings use the same format as other timings.


Internal
---------
* Commentary and organization in default/package myclirc file.


v1.68.1 (2026/04/16)
==============

Bug Fixes
---------
* Upgrade `sqlglot` to v30.4.3, which may fix a build problem.


v1.68.0 (2026/04/13)
==============

Features
---------
* Continue to expand TIPS.
* Make `--progress` and `--checkpoint` strictly by statement.
* Allow more characters in passwords read from a file.
* Show sponsors and contributors separately in startup messages.
* Add support for expired password (sandbox) mode (#440).
* Make balanced-bracket highlight colors configurable.
* Don't persist password-change statements to history file.


Bug Fixes
---------
* Fix issue stripping multi-character end-of-statement delimiters.
* More conservative content truncation when sending to LLM APIs.
* More careful removal of redundant fuzzy completion suggestions.
* Fix a corner case when listing an empty list of favorite queries.
* Better completions refresh on changing databases or ALTERs.
* Make the return value of `FavoriteQueries.list()` a copy.
* Make multi-line detection and special cases more robust.
* Run empty `--execute` arguments instead of ignoring the flag.
* Exit with error when the `--batch` argument is an empty string.
* Avoid logging SSH passwords.


Internal
---------
* Add an `AGENTS.md`.
* Refactor `find_matches()` into smaller logical units.
* Greatly increase test coverage.
* Remove some unused code.
* Better label Codex PR reviews.
* Improve gitignored files.
* Continue improve naming for `prompt_toolkit` utilities.
* Run pytest tests in arbitrary order.
* Type annotation improvements for `parse_pygments_style()`.
* Upgrade `llm` dependency and set a minimum `pydantic_core` version.
* Refactor suggestion logic into declarative rules.
* Factor the `--batch` execution modes out of `main.py`.
* Move `--checkup` logic to the new `main_modes` with `--batch`.
* Move `--execute` logic to the new `main_modes` with `--batch`.
* Move `--list-dsn` logic to the new `main_modes` with `--batch`.
* Move `--list-ssh-config` logic to the new `main_modes` with `--batch`.
* Move REPL logic to the new `main_modes`, and refactor the REPL.
* Sort coverage report in tox suite.
* Skip more tests when a database connection is not present.
* Move SQL utilities to a new `sql_utils.py`.
* Move CLI utilities to a new `cli_utils.py`.
* Move keybinding utilities to a new `key_binding_utils.py`.
* Move interactive utilities to `interactive_utils.py`.
* Move special commands out of `main.py`.
* Modernize orthography of prompt_toolkit filters.
* Pin all GitHub Actions to hashes.
* Remove unused method `get_completions()`.


v1.67.1 (2026/03/28)
==============

Features
---------
* Respond to `-h` alone with the helpdoc.
* Allow `--hostname` as an alias for `--host`.
* Suggest tables with foreign key relationships for JOIN and ON (#975).
* Deprecate `$DSN` environment variable in favor of `$MYSQL_DSN`.
* Add a `--progress` progress-bar option with `--batch`.


Bug Fixes
---------
* Correct how password help is rendered in the helpdoc.
* Respect `--no-show-warnings`, overriding settings in `~/.myclirc`.


Internal
---------
* Collect CLI arguments into a dataclass.
* Clean up generated files after test runs.
* Migrate toplevel tool configurations to `pyproject.toml`.
* Migrate other toplevel files to subdirectories.
* Gather `pytest` files into a subdirectory, separated from `behave` tests.
* Refactor: better naming for `prompt_toolkit` utilities.


v1.66.0 (2026/03/21)
==============

Features
---------
* Add a `--batch` option as an alternative to STDIN.
* Deprecate `$MYSQL_UNIX_PORT` environment variable in favor of `$MYSQL_UNIX_SOCKET`.
* Support `--username` and `$MYSQL_USER` to set username.


Bug Fixes
---------
* Revert suppression of warnings when `sqlglotrs` is installed (fixed upstream).
* Update `cli_helpers` to v2.12.0, fixing a `preserve_whitespace` bug with `tabulate`.


Internal
--------
* Harden `codex-review` workflow against script injection from untrusted PR metadata.
* Handle Click exceptions by hand.
* Connect toolbar tests to the test database.


v1.65.1 (2026/03/18)
==============

Bug Fixes
---------
* Require `sqlglot` 30.x.


v1.65.0 (2026/03/16)
==============

Features
---------
* Add prompt format string for literal backslash.
* Add collation completions, and complete charsets in more positions.


Bug Fixes
---------
* Suppress warnings when `sqlglotrs` is installed.
* Improve completions after operators, by recognizing more operators.


v1.64.0 (2026/03/13)
==============

Features
---------
* Add `-r` raw mode to `system` command.
* Set timeouts, show exit codes, and improve formatting for `system` commands.
* Add a dependencies section to `--checkup`.


Bug Fixes
---------
* Require `sqlglot` 29.x, suppressing a deprecation warning.


v1.63.0 (2026/03/12)
==============

Features
---------
* Make short toolbar message show after one prompt.


Internal
---------
* Migrate more repeated values to `constants.py`.
* Support `sqlglot` 28 and 29.


v1.62.0 (2026/03/07)
==============

Features
---------
* Dynamic terminal titles based on prompt format strings.
* Ability to turn off the toolbar.
* Add completions for introducers on literals.
* Load whole-line autosuggest candidates in a background thread for speed.


Bug Fixes
---------
* Improve query cancellation on control-c.
* Improve refresh of some format strings in the toolbar.
* Improve keyring storage, requiring re-entering most keyring passwords.
* Improve sentinel value for `--password` without argument.


Internal
---------
* Require a more recent version of the `wcwidth` library.
* Make `safe_invalidate_display` function safer.


v1.61.0 (2026/03/07)
==============

Features
---------
* Allow shorter timeout lengths after pressing Esc, for vi-mode.
* Let tab and control-space behaviors be configurable.
* Add short hostname prompt format string.


v1.60.0 (2026/03/05)
==============

Features
---------
* Prioritize common functions in the "value" position.
* Improve value-position keywords.
* Allow warning-count in status output to be styled.


Bug Fixes
---------
* Fix crash for completion edge case (#1668).
* Update to a `cli_helpers` version with a `tabulate` bugfix.


v1.59.0 (2026/03/03)
==============

Features
---------
* Offer filename completions on more special commands, such as `\edit`.
* Allow styling of status and timings text.
* Set up customization of prompt/continuation colors in `~/.myclirc`.
* Allow customization of the toolbar with prompt format strings.
* Add warnings-count prompt format strings: `\w` and `\W`.
* Handle/document more attributes in the `[colors]` section of `~/.myclirc`.
* Enable customization of table border color/attributes in `~/.myclirc`.
* Complete much more precisely in the "value" position.


Bug Fixes
---------
* Make toolbar widths consistent on toggle actions.
* Don't write ANSI prompt escapes to `tee` output.


Internal
---------
* Use prompt_toolkit's `bell()`.
* Refactor `SQLResult` dataclass.
* Avoid depending on string matches into host info.
* Add more URL constants.
* Set `$VISUAL` whenever `$EDITOR` is set.
* Fix tempfile leak in test suite.
* Avoid refreshing the prompt unless needed.


v1.58.0 (2026/02/28)
==============

Features
---------
* Add `\bug` command.
* Let the `F1` key open a browser to mycli.net/docs and emit help text.
* Add documentation index URL to inline help.
* Rewrite bottom toolbar, showing more statuses, but staying compact.
* Let `help <keyword>` list similar keywords when not found.
* Optionally highlight fuzzy search previews.
* Make `\edit` synonymous with the `\e` command.
* Add environment variable section to `--checkup`.


Bug Fixes
---------
* Force a prompt_toolkit refresh after fzf history search to avoid display glitches.
* Include `status` footer in paged output.
* Ensure fullscreen in fuzzy history search.


Documentation
---------
* Add `help <keyword>` to TIPS.
* Refine inline help descriptions.
* Add `$VISUAL` environment variable hint to TIPS.


Internal
---------
* Better tests for `null_string` configuration option.
* Better cleanup of resources in the test suite.
* Simplify prettify/unprettify handlers.
* Make prettify/unprettify logic more robust.


v1.57.0 (2026/02/25)
==============

Features
---------
* Add extra error output on connection failure for possible SSL mismatch (#1584).
* Bind alternate terminal sequences for function keys F2 - F4.
* Add `llm help` subcommand.
* Rewrite `help` table.
* Remove "info" counter from fzf history-search UI.


Bug Fixes
---------
* Let interactive changes to the prompt format respect dynamically-computed values.
* Better handle arguments to `system cd`.
* Fix missing keepalives in `\e` prompt loop.
* Always strip trailing newlines with `\e`.
* Fix `\llm` without arguments, and remove debug output.


Documentation
---------
* Startup tips: add right-arrow key binding.
* Startup tips: add control-space and the `min_completion_trigger` setting.
* Startup tips: add history-search bindings.
* Prefer `https` protocol over `http` in documentation.


Internal
---------
* Remove outdated email address in `pyproject.toml`.
* Set well-known URL values in `pyproject.toml`.


v1.56.0 (2026/02/23)
==============

Features
---------
* Let the `--dsn` argument accept literal DSNs as well as aliases.
* Accept `--character-set` as an alias for `--charset` at the CLI.
* Add SSL/TLS version to `status` output.
* Accept `socket` as a DSN query parameter.
* Accept new-style `ssl_mode` in DSN URI query parameters, to match CLI argument.
* Fully deprecate the built-in SSH functionality.
* Let `--keepalive-ticks` be set per-connection, as a CLI option or DSN parameter.
* Accept `character_set` as a DSN query parameter.
* Don't attempt SSL for local socket connections when in "auto" SSL mode.
* Add prompt format string for SSL/TLS version of the connection.
* Add prompt format strings for displaying uptime.
* Add batch mode to startup tips.
* Update startup tips with new options.


Bug Fixes
---------
* Make `--ssl-capath` argument a directory.
* Allow users to use empty passwords without prompting or any configuration (#1584).
* Check the existence of a socket more directly in `status`.
* Allow multi-line SQL statements in batch mode on the standard input.
* Fix extraneous prompt refresh on every keystroke.


v1.55.0 (2026/02/20)
==============

Features
---------
* `--checkup` now checks for external executables.


Bug Fixes
---------
* Improve completion suggestions within backticks.
* Watch command now returns correct time when run as part of a multi-part query (#1565).
* Don't diagnose free-entry sections such as `[favorite_queries]` in `--checkup`.
* When accepting a filename completion, fill in leading `./` if given.


Internal
--------
* Bump `cli_helpers` to non-yanked version.


v1.54.1 (2026/02/17)
==============

Bug Fixes
--------
* Don't offer autocomplete suggestions when the cursor is within a string.
* Catch `getpwuid` error on unknown socket owner.


Internal
--------
* Tune Codex reviews.
* Refactor `is_inside_quotes()` detection.


v1.54.0 (2026/02/16)
==============

Features
--------
* Add many CLI flags to startup tips.
* Accept all special commands without trailing semicolons in multi-line mode.
* Add prompt format strings for socket connections.
* Optionally defer auto-completions until a minimum number of characters is typed.
* Make the completion interface more responsive using a background thread.
* Option to suppress control-d exit behavior.
* Better support Truecolor terminals.
* Ability to send app-layer keepalive pings to the server.
* Add `WITH`, `EXPLAIN`, and `LEFT JOIN` to favorite keyword suggestions.
* Let the Escape key cancel completion popups.


Bug Fixes
---------
* Correct parameterization for completion queries.
* Grammar nits in help display.


Internal
--------
* Prefer `yield from` over yielding in a loop.
* Update `ruff` linter and CI.
* Update `LICENSE.txt` for dates and GitHub detection.
* Update key feature list in `README.md`, syncing with web.
* Sync prompt format string commentary with web.
* Add a GitHub Actions workflow to run Codex review on pull requests.
* Remove vim-style exit sequence which had no effect.
* Pin dependencies more tightly in `pyproject.toml`.
* Exclude more documentation files from CI.


v1.53.0 (2026/02/12)
==============

Features
--------
* Add all `~/.myclirc` entries/sections to startup tips.


Bug Fixes
---------
* Fix `\dt+ table_name` returning empty results.
* Further bulletproof generating completions on stored procedures.


Internal
--------
* Add GitHub Issue templates.


v1.52.0 (2026/02/11)
==============

Features
--------
* Suggest tables/views that contain the given columns first when provided in a SELECT query.


Bug Fixes
--------
* Reduce duplicated `--checkup` output.
* Handle errors generating completions on stored procedures.
* Fix whitespace/inline comments breaking destructive `UPDATE … WHERE` statement detection.


Internal
--------
* Let CI ignore additional documentation files.
* Upgrade `cli_helpers` library to v2.10.0.
* Organize startup tips.


v1.51.1 (2026/02/09)
==============

Features
--------
* Options to limit size of LLM prompts; cache LLM prompt data.
* Add startup usage tips.
* Move `main.ssl_mode` config option to `connection.default_ssl_mode`.
* Add "unsupported" and "deprecated" `--checkup` sections.


Bug Fixes
--------
* Correct mangled schema info sent in LLM prompts.
* Give destructive warning on multi-table `UPDATE`s.


v1.50.0 (2026/02/07)
==============

Features
--------
* Deprecate reading configuration values from `my.cnf` files.
* Add `--checkup` mode to show unconfigured new features.
* Add `binary_display` configuration option.


Bug Fixes
--------
* Link to `--ssl`/`--no-ssl` GitHub issue in deprecation warning.
* Don't emit keyring-updated message unless needed.
* Include port and socket in keyring identifier.


v1.49.0 (2026/02/02)
==============

Features
--------
* "Eager" completions for the `source` command, limited to `*.sql` files.
* Suggest column names from all tables in the current database after SELECT (#212).
* Put fuzzy completions more often to the bottom of the suggestion list.
* Store and retrieve passwords using the system keyring.


Bug Fixes
--------
* Refactor completions for special commands, with minor casing fixes.
* Raise `--password-file` higher in the precedence of password specification.
* Fix regression: show username in password prompt.


Internal
--------
* Remove `align_decimals` preprocessor, which had no effect.
* Fix TLS deprecation warning in test suite.
* Convert importlib read_text and open_text uses to newer files() syntax.
* Update Pull Request template.


v1.48.0 (2026/01/27)
==============

Features
--------
* Right-align numeric columns, and make the behavior configurable.
* Add completions for stored procedures.
* Escape database completions.
* Offer completions on `CREATE TABLE ... LIKE`.
* Use 0x-style hex literals for binaries in SQL output formats.


Bug Fixes
--------
* Better respect case when `keyword_casing` is `auto`.
* Fix error when selecting from an empty table.
* Let favorite queries contain special commands.
* Render binary values more consistently as hex literals.
* Offer format completions on special command `\Tr`/`redirectformat`.


v1.47.0 (2026/01/24)
==============

Features
--------
* Add a `--checkpoint=` argument to log successful queries in batch mode.
* Add `--throttle` option for batch mode.


Bug Fixes
--------
* Fix timediff output when the result is a negative value (#1113).
* Don't offer completions for numeric text.


v1.46.0 (2026/01/22)
==============

Features
--------
* Add `--unbuffered` mode which fetches rows as needed, to save memory.
* Default to standards-compliant `utf8mb4` character set.
* Stream input from STDIN to consume less memory, adding `--noninteractive` and `--format=` CLI arguments.
* Remove suggested quoting on completions for identifiers with uppercase.
* Allow table names to be completed with leading schema names.
* Soft deprecate the built-in SSH features.
* Add true fuzzy-match completions with rapidfuzz.


Bug Fixes
--------
* Fix CamelCase fuzzy matching.
* Place special commands first in the list of completion candidates, and remove duplicates.


v1.45.0 (2026/01/20)
==============

Features
--------
* Make password options also function as flags. Reworked password logic to prompt user as early as possible (#341).
* More complete and up-to-date set of MySQL reserved words for completions.
* Place exact-leading completions first.
* Allow history file location to be configured.
* Make destructive-warning keywords configurable.
* Smarter fuzzy completion matches.


Bug Fixes
--------
* Respect `--logfile` when using `--execute` or standard input at the shell CLI.
* Gracefully catch Paramiko parsing errors on `--list-ssh-config`.
* Downgrade to Paramiko 3.5.1 to avoid crashing on DSA SSH keys.
* Offer schema name completions in `GRANT ... ON` forms.


v1.44.2 (2026/01/13)
==============

Bug Fixes
--------
* Update watch query output to display the correct execution time on all iterations (#763).
* Use correct database (if applicable) when reconnecting after a connection loss (#1437).

Internal
--------
* Create new data class to handle SQL/command results to make further code improvements easier.


v1.44.1 (2026/01/10)
==============

Bug Fixes
--------
* Let `sqlparse` accept arbitrarily-large queries.


v1.44.0 (2026/01/08)
==============

Features
--------
* Add enum value completions for WHERE/HAVING clauses. (#790)
* Add `show_favorite_query` config option to control query printing when running favorite queries. (#1118)


v1.43.1 (2026/01/03)
==============

Bug Fixes
--------
* Prompt for password within SSL-auto retry flow.


v1.43.0 (2026/01/02)
==============

Features
--------
* Update query processing functions to allow automatic show_warnings to work for more code paths like DDL.
* Add new ssl_mode config / --ssl-mode CLI option to control SSL connection behavior. This setting will supersede the
  existing --ssl/--no-ssl CLI options, which are deprecated and will be removed in a future release.
* Rework reconnect logic to actually reconnect or create a new connection instead of simply changing the database (#746).
* Configurable string for missing values (NULLs) in outputs.


Bug Fixes
--------
* Update the prompt display logic to handle an edge case where a socket is used without
  a host being parsed from any other method (#707).


Internal
--------
* Refine documentation for Windows.
* Target Python 3.10 for linting.
* Use fully-qualified pymysql exception classes.


v1.42.0 (2025/12/20)
==============

Features
--------
* Add support for the automatic displaying of warnings after a SQL statement is executed.
  May be set with the commands \W and \w, in the config file with show_warnings, or
  with --show-warnings/--no-show-warnings on the command line.


Internal
--------
* Improve robustness for flaky tests when publishing.
* Improve type annotations for latest mypy/type stubs.
* Set mypy version more strictly.


v1.41.2 (2025/11/24)
==============

Bug Fixes
--------
* Close connection to server properly to avoid "Aborted connection" warnings in server logs.

Internal
--------
* Add ruff to development dependencies.
* Update contributing guidelines to match GitHub pull request checklist.


v1.41.1 (2025/11/15)
==============

Bug Fixes
--------
* Upgrade `click` to v8.3.1, resolving a longstanding pager bug.


Internal
--------
* Include LLM dependencies in tox configuration.


v1.41.0 (2025/11/01)
==============

Features
--------
* Make LLM dependencies an optional extra.


Bug Fixes
--------
* Let LLM commands respect show-timing configuration.


Internal
--------
* Add mypy to Pull Request template.
* Enable flake8-bugbear lint rules.
* Fix flaky editor-command tests in CI.
* Require release format of `changelog.md` when making a release.
* Improve type annotations on LLM driver.


v1.40.0 (2025/10/14)
==============

Features
--------
* Support reconnecting to mysql server when the server restarts.


Internal
--------
* Test on Python 3.14.
* Switch from pyaes to pycryptodomex as it seems to be more actively maintained.


v1.39.1 (2025/10/06)
==============

Bug Fixes
--------
* Don't require `--ssl` argument when other SSL arguments are given.


v1.39.0 (2025/09/30)
==============

Features
--------
* Support only Python 3.10+.


Bug Fixes
--------
* Fixes use of incorrect ssl config after retrying connection with prompted password.
* Fix ssl_context always created.


Internal
--------
Typing fix for `pymysql.connect()`.


v1.38.4 (2025/09/06)
==============

Bug Fixes
--------
* Limit Alt-R bindings to Emacs mode.
* Fix timing being printed twice.


Internal
--------
* Only read "my" configuration files once, rather than once per call to read_my_cnf_files.


v1.38.3 (2025/08/21)
==============

Bug Fixes
--------
* Fix the infinite looping when `\llm` is called without args.


v1.38.2 (2025/08/19)
======================

Bug Fixes
--------
* Fix failure to save Favorite Queries.


v1.38.1 (2025/08/19)
======================

Bug Fixes
--------
* Partially fix Favorite Query completion crash.


Internal
--------
* Improve CI workflow naming.


v1.38.0 (2025/08/16)
======================

Features
--------
* Add LLM support.


Bug Fixes
--------
* Improve missing ssh-extras message.
* Fix repeated control-r in traditional reverse isearch.
* Fix spelling of `ssl-verify-server-cert` option.
* Improve handling of `ssl-verify-server-cert` False values.
* Guard against missing contributors file on startup.
* Friendlier errors on password-file failures.
* Better handle empty-string passwords.
* Permit empty-string passwords at the interactive prompt.


Internal
--------
* Improve pull request template lint commands.
* Complete typehinting the non-test codebase.
* Modernization: conversion to f-strings.
* Modernization: remove more Python 2 compatibility logic.


v1.37.1 (2025/07/28)
======================

Internal
--------

* Align LICENSE with SPDX format.
* Fix deprecated `license` specification format in `pyproject.toml`.


v1.37.0 (2025/07/28)
======================

Features
--------
* Show username in password prompt.
* Add `mysql` and `mysql_unicode` table formats.


Bug Fixes
--------
* Help Windows installations find a working default pager.


Internal
--------

* Support only Python 3.9+ in `pyproject.toml`.
* Add linting suggestion to pull request template.
* Make CI names and properties more consistent.
* Enable typechecking for most of the non-test codebase.
* CI: turn off fail-fast matrix strategy.
* Remove unused Python 2 compatibility code.
* Also run CI tests without installing SSH extra dependencies.
* Update `cli_helpers` dependency, and list of table formats.


v1.36.0 (2025/07/19)
======================

Features
--------
* Make control-r reverse search style configurable.
* Make fzf search key bindings more compatible with traditional isearch.


Bug Fixes
--------

* Better reset after pipe command failures.


Internal
--------

* Add limited typechecking to CI.


v1.35.0 (2025/07/18)
======================

Features
--------

* Support chained pipe operators such as `select first_name from users $| grep '^J' $| head -10`.
* Support trailing file redirects after pipe operators, such as `select 10 $| tail -1 $> ten.txt`.


v1.34.4 (2025/07/15)
======================

Bug Fixes
--------

* Fix old-style `\pipe_once`.


v1.34.3 (2025/07/14)
======================

Bug Fixes
--------

* Use only `communicate()` to communicate with subprocess.


v1.34.2 (2025/07/12)
======================

Bug Fixes
--------

* Use plain `print()` to communicate with subprocess.


v1.34.1 (2025/07/12)
======================

Internal
--------

* Bump cli_helpers dependency for corrected output formats.


v1.34.0 (2025/07/11)
======================

Features
--------

* Post-save command hook for redirected output.

Internal
--------

* Documentation cleanup.
* Bump cli_helpers dependency for more output formats.


v1.33.0 (2025/07/07)
======================

Features
--------

* Keybindings to insert current date/datetime.
* Improve feedback when running external commands.
* Independent format for redirected output.
* Trailing shell-style redirect syntax.


Internal
--------

* Remove `requirements-dev.txt` in favor of uv/`pyproject.toml`.


v1.32.0 (2025/07/04)
======================

Features
--------

* Support SSL query parameters on DSNs.
* More information and care on KeyboardInterrupt.

Internal
--------

* Work on passing `ruff check` linting.
* Relax expectation for unreliable test.
* Bump sqlglot version to v26 and add rs extras.


v1.31.2 (2025/05/01)
===================

Bug Fixes
---------

* Let table-name extraction work on multi-statement inputs.


Internal
--------

* Work on passing `ruff check` linting.
* Remove backward-compatibility hacks.
* Pin more GitHub Actions and add Dependabot support.
* Enable xpassing test.


v1.31.1 (2025/04/25)
===================

Internal
--------

* skip style checks on Publish action


v1.31.0 (NEVER RELEASED)
===================

Features
--------
* Added explicit error handle to get_password_from_file with EAFP.
* Use the "history" scheme for fzf searches.
* Deduplicate history in fzf searches.
* Add a preview window to fzf history searches.

Internal
--------

* New Project Lead: [Roland Walker](https://github.com/rolandwalker)
* Update sqlparse to <=0.6.0
* Typing/lint fixes.


v1.30.0 (2025/04/19)
===================

Features
--------

* DSN specific init-command in myclirc. Fixes (#1195)
* Add `\\g` to force the horizontal output.


v1.29.2 (2024/12/11)
===================

Internal
--------

* Exclude tests from the python package.

v1.29.1 (2024/12/11)
===================

Internal
--------

* Fix the GH actions to publish a new version.

v1.29.0 (NEVER RELEASED)
=======================

Bug Fixes
----------

* fix SSL through SSH jump host by using a true python socket for a tunnel
* Fix mycli crash when connecting to Vitess

Internal
---------

* Modernize to use PEP-621. Use `uv` instead of `pip` in GH actions.
* Remove Python 3.8 and add Python 3.13 in test matrix.

v1.28.0 (2024/11/10)
======================

Features
---------

* Added fzf history search functionality. The feature can switch between the old implementation and the new one based on the presence of the fzf binary.

Bug Fixes
----------

* Fixes `Database connection failed: error('unpack requires a buffer of 4 bytes')`
* Only show keyword completions after *
* Enable fuzzy matching for keywords

v1.27.2 (2024/04/03)
===================

Bug Fixes
----------

* Don't use default prompt when one is not supplied to the --prompt option.

v1.27.1 (2024/03/28)
===================

Bug Fixes
----------

* Don't install tests.
* Do not ignore the socket passed with the -S option, even when no port is passed
* Fix unexpected exception when using dsn without username & password (Thanks: [Will Wang])
* Let the `--prompt` option act normally with its predefined default value

Internal
---------

* paramiko is newer than 2.11.0 now, remove version pinning `cryptography`.
* Drop support for Python 3.7

v1.27.0 (2023/08/11)
===================

Features
---------

* Detect TiDB instance, show in the prompt, and use additional keywords.
* Fix the completion order to show more commonly-used keywords at the top.

Bug Fixes
----------

* Better handle empty statements in un/prettify
* Remove vi-mode bindings for prettify/unprettify.
* Honor `\G` when executing from commandline with `-e`.
* Correctly report the version of TiDB.
* Revised `botton` spelling mistakes with `bottom` in `mycli/clitoolbar.py`

v1.26.1 (2022/09/01)
===================

Bug Fixes
----------

* Require Python 3.7 in `setup.py`

v1.26.0 (2022/09/01)
===================

Features
---------

* Add `--ssl` flag to enable ssl/tls.
* Add `pager` option to `~/.myclirc`, for instance `pager = 'pspg --csv'` (Thanks: [BuonOmo])
* Add prettify/unprettify keybindings to format the current statement using `sqlglot`.

Features
---------

* Add `--tls-version` option to control the tls version used.

Internal
---------

* Pin `cryptography` to suppress `paramiko` warning, helping CI complete and presumably affecting some users.
* Upgrade some dev requirements
* Change tests to always use databases prefixed with 'mycli_' for better security

Bug Fixes
----------

* Support for some MySQL compatible databases, which may not implement connection_id().
* Fix the status command to work with missing 'Flush_commands' (mariadb)
* Ignore the user of the system [myslqd] config.

v1.25.0 (2022/04/02)
===================

Features
---------

* Add `beep_after_seconds` option to `~/.myclirc`, to ring the terminal bell after long queries.

v1.24.4 (2022/03/30)
===================

Internal
---------

* Upgrade Ubuntu VM for runners as Github has deprecated it

Bug Fixes
----------

* Change in main.py - Replace the `click.get_terminal_size()` with `shutil.get_terminal_size()`

v1.24.3 (2022/01/20)
===================

Bug Fixes
----------

* Upgrade cli_helpers to workaround Pygments regression.

v1.24.2 (2022/01/11)
===================

Bug Fixes
----------

* Fix autocompletion for more than one JOIN
* Fix the status command when connected to TiDB or other servers that don't implement 'Threads\_connected'
* Pin pygments version to avoid a breaking change

v1.24.1
=======

Bug Fixes
---------

* Restore dependency on cryptography for the interactive password prompt

Internal
---------

* Deprecate Python mock

v1.24.0
======

Bug Fixes
----------

* Allow `FileNotFound` exception for SSH config files.
* Fix startup error on MySQL < 5.0.22
* Check error code rather than message for Access Denied error
* Fix login with ~/.my.cnf files

Features
---------

* Add `-g` shortcut to option `--login-path`.
* Alt-Enter dispatches the command in multi-line mode.
* Allow to pass a file or FIFO path with --password-file when password is not specified or is failing (as suggested in this best-practice <https://www.netmeister.org/blog/passing-passwords.html>)

Internal
---------

* Remove unused function is_open_quote()
* Use importlib, instead of file links, to locate resources
* Test various host-port combinations in command line arguments
* Switched from Cryptography to pyaes for decrypting mylogin.cnf

v1.23.2
======

Bug Fixes
----------

* Ensure `--port` is always an int.

v1.23.1
======

Bug Fixes
----------

* Allow `--host` without `--port` to make a TCP connection.

v1.23.0
======

Bug Fixes
----------

* Fix config file include logic

Features
---------

* Add an option `--init-command` to execute SQL after connecting (Thanks: [KITAGAWA Yasutaka]).
* Use InputMode.REPLACE_SINGLE
* Add support for ANSI escape sequences for coloring the prompt.
* Allow customization of Pygments SQL syntax-highlighting styles.
* Add a `\clip` special command to copy queries to the system clipboard.
* Add a special command `\pipe_once` to pipe output to a subprocess.
* Add an option `--charset` to set the default charset when connect database.

Bug Fixes
----------

* Fixed compatibility with sqlparse 0.4 (Thanks: [mtorromeo]).
* Fixed iPython magic (Thanks: [mwcm]).
* Send "Connecting to socket" message to the standard error.
* Respect empty string for prompt_continuation via `prompt_continuation = ''` in `.myclirc`
* Fix \once -o to overwrite output whole, instead of line-by-line.
* Dispatch lines ending with `\e` or `\clip` on return, even in multiline mode.
* Restore working local `--socket=<UDS>` (Thanks: [xeron]).
* Allow backtick quoting around the database argument to the `use` command.
* Avoid opening `/dev/tty` when `--no-warn` is given.
* Fixed some typo errors in `README.md`.

v1.22.2
======

Bug Fixes
----------

* Make the `pwd` module optional.

v1.22.1
======

Bug Fixes
----------

* Fix the breaking change introduced in PyMySQL 0.10.0. (Thanks: [Amjith]).

Features
---------

* Add an option `--ssh-config-host` to read ssh configuration from OpenSSH configuration file.
* Add an option `--list-ssh-config` to list ssh configurations.
* Add an option `--ssh-config-path` to choose ssh configuration path.

Bug Fixes
----------

* Fix specifying empty password with `--password=''` when config file has a password set (Thanks: [Zach DeCook]).

v1.21.1
======

Bug Fixes
----------

* Fix broken auto-completion for favorite queries (Thanks: [Amjith]).
* Fix undefined variable exception when running with --no-warn (Thanks: [Georgy Frolov])
* Support setting color for null value (Thanks: [laixintao])

v1.21.0
======

Features
---------

* Added DSN alias name as a format specifier to the prompt (Thanks: [Georgy Frolov]).
* Mark `update` without `where`-clause as destructive query (Thanks: [Klaus Wünschel]).
* Added DELIMITER command (Thanks: [Georgy Frolov])
* Added clearer error message when failing to connect to the default socket.
* Extend main.is_dropping_database check with create after delete statement.
* Search `${XDG_CONFIG_HOME}/mycli/myclirc` after `${HOME}/.myclirc` and before `/etc/myclirc` (Thanks: [Takeshi D. Itoh])

Bug Fixes
----------

* Allow \o command more than once per session (Thanks: [Georgy Frolov])
* Fixed crash when the query dropping the current database starts with a comment (Thanks: [Georgy Frolov])

Internal
---------

* deprecate python versions 2.7, 3.4, 3.5; support python 3.8

v1.20.1
======

Bug Fixes
----------

* Fix an error when using login paths with an explicit database name (Thanks: [Thomas Roten]).

v1.20.0
======

Features
----------

* Auto find alias dsn when `://` not in `database` (Thanks: [QiaoHou Peng]).
* Mention URL encoding as escaping technique for special characters in connection DSN (Thanks: [Aljosha Papsch]).
* Pressing Alt-Enter will introduce a line break. This is a way to break up the query into multiple lines without switching to multi-line mode. (Thanks: [Amjith Ramanujam]).
* Use a generator to stream the output to the pager (Thanks: [Dick Marinus]).

Bug Fixes
----------

* Fix the missing completion for special commands (Thanks: [Amjith Ramanujam]).
* Fix favorites queries being loaded/stored only from/in default config file and not --myclirc (Thanks: [Matheus Rosa])
* Fix automatic vertical output with native syntax style (Thanks: [Thomas Roten]).
* Update `cli_helpers` version, this will remove quotes from batch output like the official client (Thanks: [Dick Marinus])
* Update `setup.py` to no longer require `sqlparse` to be less than 0.3.0 as that just came out and there are no notable changes. ([VVelox])
* workaround for ConfigObj parsing strings containing "," as lists (Thanks: [Mike Palandra])

Internal
---------

* fix unhashable FormattedText from prompt toolkit in unit tests (Thanks: [Dick Marinus]).

v1.19.0
======

Internal
---------

* Add Python 3.7 trove classifier (Thanks: [Thomas Roten]).
* Fix pytest in Fedora mock (Thanks: [Dick Marinus]).
* Require `prompt_toolkit>=2.0.6` (Thanks: [Dick Marinus]).

Features
---------

* Add Token.Prompt/Continuation (Thanks: [Dick Marinus]).
* Don't reconnect when switching databases using use (Thanks: [Angelo Lupo]).
* Handle MemoryErrors while trying to pipe in large files and exit gracefully with an error (Thanks: [Amjith Ramanujam])

Bug Fixes
----------

* Enable Ctrl-Z to suspend the app (Thanks: [Amjith Ramanujam]).

v1.18.2
======

Bug Fixes
----------

* Fixes database reconnecting feature (Thanks: [Yang Zou]).

Internal
---------

* Update Twine version to 1.12.1 (Thanks: [Thomas Roten]).
* Fix warnings for running tests on Python 3.7 (Thanks: [Dick Marinus]).
* Clean up and add behave logging (Thanks: [Dick Marinus]).

v1.18.1
======

Features
---------

* Add Keywords: TINYINT, SMALLINT, MEDIUMINT, INT, BIGINT (Thanks: [QiaoHou Peng]).

Internal
---------

* Update prompt toolkit (Thanks: [Jonathan Slenders], [Irina Truong], [Dick Marinus]).

v1.18.0
======

Features
---------

* Display server version in welcome message (Thanks: [Irina Truong]).
* Set `program_name` connection attribute (Thanks: [Dick Marinus]).
* Use `return` to terminate a generator for better Python 3.7 support (Thanks: [Zhongyang Guan]).
* Add `SAVEPOINT` to SQLCompleter (Thanks: [Huachao Mao]).
* Connect using a SSH transport (Thanks: [Dick Marinus]).
* Add `FROM_UNIXTIME` and `UNIX_TIMESTAMP` to SQLCompleter (Thanks: [QiaoHou Peng])
* Search `${PWD}/.myclirc`, then `${HOME}/.myclirc`, lastly `/etc/myclirc` (Thanks: [QiaoHao Peng])

Bug Fixes
----------

* When DSN is used, allow overrides from mycli arguments (Thanks: [Dick Marinus]).
* A DSN without password should be allowed (Thanks: [Dick Marinus])

Bug Fixes
----------

* Convert `sql_format` to unicode strings for py27 compatibility (Thanks: [Dick Marinus]).
* Fixes mycli compatibility with pbr (Thanks: [Thomas Roten]).
* Don't align decimals for `sql_format` (Thanks: [Dick Marinus]).

Internal
---------

* Use fileinput (Thanks: [Dick Marinus]).
* Enable tests for Python 3.7 (Thanks: [Thomas Roten]).
* Remove `*.swp` from gitignore (Thanks: [Dick Marinus]).

v1.17.0
=======

Features
----------

* Add `CONCAT` to SQLCompleter and remove unused code (Thanks: [caitinggui])
* Do not quit when aborting a confirmation prompt (Thanks: [Thomas Roten]).
* Add option list-dsn (Thanks: [Frederic Aoustin]).
* Add verbose option for list-dsn, add tests and clean up code (Thanks: [Dick Marinus]).

Bug Fixes
----------

* Add enable_pager to the config file (Thanks: [Frederic Aoustin]).
* Mark `test_sql_output` as a dbtest (Thanks: [Dick Marinus]).
* Don't crash if the log/history file directories don't exist (Thanks: [Thomas Roten]).
* Unquote dsn username and password (Thanks: [Dick Marinus]).
* Output `Password:` prompt to stderr (Thanks: [ushuz]).
* Mark `alter` as a destructive query (Thanks: [Dick Marinus]).
* Quote CSV fields (Thanks: [Thomas Roten]).
* Fix `thanks_picker` (Thanks: [Dick Marinus]).

Internal
---------

* Refactor Destructive Warning behave tests (Thanks: [Dick Marinus]).

v1.16.0
=======

Features
---------

* Add DSN aliases to the config file (Thanks: [Frederic Aoustin]).

Bug Fixes
----------

* Do not try to connect to a unix socket on Windows (Thanks: [Thomas Roten]).

v1.15.0
=======

Features
---------

* Add sql-update/insert output format. (Thanks: [Dick Marinus]).
* Also complete aliases in WHERE. (Thanks: [Dick Marinus]).

v1.14.0
=======

Features
---------

* Add `watch [seconds] query` command to repeat a query every [seconds] seconds (by default 5). (Thanks: [David Caro](https://github.com/Terseus))
* Default to unix socket connection if host and port are unspecified. This simplifies authentication on some systems and matches mysql behaviour.
* Add support for positional parameters to favorite queries. (Thanks: [Scrappy Soft](https://github.com/scrappysoft))

Bug Fixes
----------

* Fix source command for script in current working directory. (Thanks: [Dick Marinus]).
* Fix issue where the `tee` command did not work on Python 2.7 (Thanks: [Thomas Roten]).

Internal Changes
-----------------

* Drop support for Python 3.3 (Thanks: [Thomas Roten]).

* Make tests more compatible between different build environments. (Thanks: [David Caro])
* Merge `_on_completions_refreshed` and `_swap_completer_objects` functions (Thanks: [Dick Marinus]).

v1.13.1
=======

Bug Fixes
----------

* Fix keyword completion suggestion for `SHOW` (Thanks: [Thomas Roten]).
* Prevent mycli from crashing when failing to read login path file (Thanks: [Thomas Roten]).

Internal Changes
-----------------

* Make tests ignore user config files (Thanks: [Thomas Roten]).

v1.13.0
=======

Features
---------

* Add file name completion for source command (issue #500). (Thanks: [Irina Truong]).

Bug Fixes
----------

* Fix UnicodeEncodeError when editing sql command in external editor (Thanks: Klaus Wünschel).
* Fix MySQL4 version comment retrieval (Thanks: [François Pietka])
* Fix error that occurred when outputting JSON and NULL data (Thanks: [Thomas Roten]).

v1.12.1
=======

Bug Fixes
----------

* Prevent missing MySQL help database from causing errors in completions (Thanks: [Thomas Roten]).
* Fix mycli from crashing with small terminal windows under Python 2 (Thanks: [Thomas Roten]).
* Prevent an error from displaying when you drop the current database (Thanks: [Thomas Roten]).

Internal Changes
-----------------

* Use less memory when formatting results for display (Thanks: [Dick Marinus]).
* Preliminary work for a future change in outputting results that uses less memory (Thanks: [Dick Marinus]).

v1.12.0
=======

Features
---------

* Add fish-style auto-suggestion from history. (Thanks: [Amjith Ramanujam])

v1.11.0
=======

Features
---------

* Handle reserved space for completion menu better in small windows. (Thanks: [Thomas Roten]).
* Display current vi mode in toolbar. (Thanks: [Thomas Roten]).
* Opening an external editor will edit the last-run query. (Thanks: [Thomas Roten]).
* Output once special command. (Thanks: [Dick Marinus]).
* Add special command to show create table statement. (Thanks: [Ryan Smith])
* Display all result sets returned by stored procedures (Thanks: [Thomas Roten]).
* Add current time to prompt options (Thanks: [Thomas Roten]).
* Output status text in a more intuitive way (Thanks: [Thomas Roten]).
* Add colored/styled headers and odd/even rows (Thanks: [Thomas Roten]).
* Keyword completion casing (upper/lower/auto) (Thanks: [Irina Truong]).

Bug Fixes
----------

* Fixed incorrect timekeeping when running queries from a file. (Thanks: [Thomas Roten]).
* Do not display time and empty line for blank queries (Thanks: [Thomas Roten]).
* Fixed issue where quit command would sometimes not work (Thanks: [Thomas Roten]).
* Remove shebang from main.py (Thanks: [Dick Marinus]).
* Only use pager if output doesn't fit. (Thanks: [Dick Marinus]).
* Support tilde user directory for output file names (Thanks: [Thomas Roten]).
* Auto vertical output is a little bit better at its calculations (Thanks: [Thomas Roten]).

Internal Changes
-----------------

* Rename tests/ to test/. (Thanks: [Dick Marinus]).
* Move AUTHORS and SPONSORS to mycli directory. (Thanks: [Terje Røsten] []).
* Switch from pycryptodome to cryptography (Thanks: [Thomas Roten]).
* Add pager wrapper for behave tests (Thanks: [Dick Marinus]).
* Behave test source command (Thanks: [Dick Marinus]).
* Test using behave the tee command (Thanks: [Dick Marinus]).
* Behave fix clean up. (Thanks: [Dick Marinus]).
* Remove output formatter code in favor of CLI Helpers dependency (Thanks: [Thomas Roten]).
* Better handle common before/after scenarios in behave. (Thanks: [Dick Marinus])
* Added a regression test for sqlparse >= 0.2.3 (Thanks: [Dick Marinus]).
* Reverted removal of temporary hack for sqlparse (Thanks: [Dick Marinus]).
* Add setup.py commands to simplify development tasks (Thanks: [Thomas Roten]).
* Add behave tests to tox (Thanks: [Dick Marinus]).
* Add missing @dbtest to tests (Thanks: [Dick Marinus]).
* Standardizes punctuation/grammar for help strings (Thanks: [Thomas Roten]).

v1.10.0
=======

Features
---------

* Add ability to specify alternative myclirc file. (Thanks: [Dick Marinus]).
* Add new display formats for pretty printing query results. (Thanks: [Amjith
  Ramanujam], [Dick Marinus], [Thomas Roten]).
* Add logic to shorten the default prompt if it becomes too long once generated. (Thanks: [John Sterling]).

Bug Fixes
----------

* Fix external editor bug (issue #377). (Thanks: [Irina Truong]).
* Fixed bug so that favorite queries can include unicode characters. (Thanks:
  [Thomas Roten]).
* Fix requirements and remove old compatibility code (Thanks: [Dick Marinus])
* Fix bug where mycli would not start due to the thanks/credit intro text.
  (Thanks: [Thomas Roten]).
* Use pymysql default conversions (issue #375). (Thanks: [Dick Marinus]).

Internal Changes
-----------------

* Upload mycli distributions in a safer manner (using twine). (Thanks: [Thomas
  Roten]).
* Test mycli using pexpect/python-behave (Thanks: [Dick Marinus]).
* Run pep8 checks in travis (Thanks: [Irina Truong]).
* Remove temporary hack for sqlparse (Thanks: [Dick Marinus]).

v1.9.0
======

Features
---------

* Add tee/notee commands for outputting results to a file. (Thanks: [Dick Marinus]).
* Add date, port, and whitespace options to prompt configuration. (Thanks: [Matheus Rosa]).
* Allow user to specify LESS pager flags. (Thanks: [John Sterling]).
* Add support for auto-reconnect. (Thanks: [Jialong Liu]).
* Add CSV batch output. (Thanks: [Matheus Rosa]).
* Add `auto_vertical_output` config to myclirc. (Thanks: [Matheus Rosa]).
* Improve Fedora install instructions. (Thanks: [Dick Marinus]).

Bug Fixes
----------

* Fix crashes occurring from commands starting with #. (Thanks: [Zhidong]).
* Fix broken PyMySQL link in README. (Thanks: [Daniël van Eeden]).
* Add various missing keywords for highlighting and autocompletion. (Thanks: [zer09]).
* Add the missing REGEXP keyword for highlighting and autocompletion. (Thanks: [cxbig]).
* Fix duplicate username entries in completion list. (Thanks: [John Sterling]).
* Remove extra spaces in TSV table format output. (Thanks: [Dick Marinus]).
* Kill running query when interrupted via Ctrl-C. (Thanks: [chainkite]).
* Read the `smart_completion` config from myclirc. (Thanks: [Thomas Roten]).

Internal Changes
-----------------

* Improve handling of test database credentials. (Thanks: [Dick Marinus]).
* Add Python 3.6 to test environments and PyPI metadata. (Thanks: [Thomas Roten]).
* Drop Python 2.6 support. (Thanks: [Thomas Roten]).
* Swap pycrypto dependency for pycryptodome. (Thanks: [Michał Górny]).
* Bump sqlparse version so pgcli and mycli can be installed together. (Thanks: [darikg]).

v1.8.1
======

Bug Fixes
----------

* Remove duplicate listing of DISTINCT keyword. (Thanks: [Amjith Ramanujam]).
* Add an try/except for AS keyword crash. (Thanks: [Amjith Ramanujam]).
* Support python-sqlparse 0.2. (Thanks: [Dick Marinus]).
* Fallback to the raw object for invalid time values. (Thanks: [Amjith Ramanujam]).
* Reset the show items when completion is refreshed. (Thanks: [Amjith Ramanujam]).

Internal Changes
-----------------

* Make the dependency of sqlparse slightly more liberal. (Thanks: [Amjith Ramanujam]).

v1.8.0
======

Features
---------

* Add support for --execute/-e commandline arg. (Thanks: [Matheus Rosa]).
* Add `less_chatty` config option to skip the intro messages. (Thanks: [Scrappy Soft]).
* Support `MYCLI_HISTFILE` environment variable to specify where to write the history file. (Thanks: [Scrappy Soft]).
* Add `prompt_continuation` config option to allow configuring the continuation prompt for multi-line queries. (Thanks: [Scrappy Soft]).
* Display login-path instead of host in prompt. (Thanks: [Irina Truong]).

Bug Fixes
----------

* Pin sqlparse to version 0.1.19 since the new version is breaking completion. (Thanks: [Amjith Ramanujam]).
* Remove unsupported keywords. (Thanks: [Matheus Rosa]).
* Fix completion suggestion inside functions with operands. (Thanks: [Irina Truong]).

v1.7.0
======

Features
---------

* Add stdin batch mode. (Thanks: [Thomas Roten]).
* Add warn/no-warn command-line options. (Thanks: [Thomas Roten]).
* Upgrade sqlparse dependency to 0.1.19. (Thanks: [Amjith Ramanujam]).
* Update features list in README.md. (Thanks: [Matheus Rosa]).
* Remove extra \n in features list in README.md. (Thanks: [Matheus Rosa]).

Bug Fixes
----------

* Enable history search via <C-r>. (Thanks: [Amjith Ramanujam]).

Internal Changes
-----------------

* Upgrade `prompt_toolkit` to 1.0.0. (Thanks: [Jonathan Slenders])

v1.6.0
======

Features
---------

* Change continuation prompt for multi-line mode to match default mysql.
* Add `status` command to match mysql's `status` command. (Thanks: [Thomas Roten]).
* Add SSL support for `mycli`. (Thanks: [Artem Bezsmertnyi]).
* Add auto-completion and highlight support for OFFSET keyword. (Thanks: [Matheus Rosa]).
* Add support for `MYSQL_TEST_LOGIN_FILE` env variable to specify alternate login file. (Thanks: [Thomas Roten]).
* Add support for `--auto-vertical-output` to automatically switch to vertical output if the output doesn't fit in the table format.
* Add support for system-wide config. Now /etc/myclirc will be honored. (Thanks: [Thomas Roten]).
* Add support for `nopager` and `\n` to turn off the pager. (Thanks: [Thomas Roten]).
* Add support for `--local-infile` command-line option. (Thanks: [Thomas Roten]).

Bug Fixes
----------

* Remove -S from `less` option which was clobbering the scroll back in history. (Thanks: [Thomas Roten]).
* Make system command work with Python 3. (Thanks: [Thomas Roten]).
* Support \G terminator for \f queries. (Thanks: [Terseus]).

Internal Changes
-----------------

* Upgrade `prompt_toolkit` to 0.60.
* Add Python 3.5 to test environments. (Thanks: [Thomas Roten]).
* Remove license meta-data. (Thanks: [Thomas Roten]).
* Skip binary tests if PyMySQL version does not support it. (Thanks: [Thomas Roten]).
* Refactor pager handling. (Thanks: [Thomas Roten])
* Capture warnings to log file. (Thanks: [Mikhail Borisov]).
* Make `syntax_style` a tiny bit more intuitive. (Thanks: [Phil Cohen]).

v1.5.2
======

Bug Fixes
----------

* Protect against port number being None when no port is specified in command line.

v1.5.1
======

Bug Fixes
----------

* Cast the value of port read from my.cnf to int.

v1.5.0
======

Features
---------

* Make a config option to enable `audit_log`. (Thanks: [Matheus Rosa]).
* Add support for reading .mylogin.cnf to get user credentials. (Thanks: [Thomas Roten]).
  This feature is only available when `pycrypto` package is installed.
* Register the special command `prompt` with the `\R` as alias. (Thanks: [Matheus Rosa]).
  Users can now change the mysql prompt at runtime using `prompt` command.
  eg:

  ```
  mycli> prompt \u@\h>
  Changed prompt format to \u@\h>
  Time: 0.001s
  amjith@localhost>
  ```

* Perform completion refresh in a background thread. Now mycli can handle
  databases with thousands of tables without blocking.
* Add support for `system` command. (Thanks: [Matheus Rosa]).
  Users can now run a system command from within mycli as follows:

  ```
  amjith@localhost:(none)>system cat tmp.sql
  select 1;
  select * from django_migrations;
  ```

* Caught and hexed binary fields in MySQL. (Thanks: [Daniel West]).
  Geometric fields stored in a database will be displayed as hexed strings.
* Treat enter key as tab when the suggestion menu is open. (Thanks: [Matheus Rosa])
* Add "delete" and "truncate" as destructive commands. (Thanks: [Martijn Engler]).
* Change \dt syntax to add an optional table name. (Thanks: [Shoma Suzuki]).
  `\dt [tablename]` will describe the columns in a table.
* Add TRANSACTION related keywords.
* Treat DESC and EXPLAIN as DESCRIBE. (Thanks: [spacewander]).

Bug Fixes
----------

* Fix the removal of whitespace from table output.
* Add ability to make suggestions for compound join clauses. (Thanks: [Matheus Rosa]).
* Fix the incorrect reporting of command time.
* Add type validation for port argument. (Thanks [Matheus Rosa])

Internal Changes
-----------------

* Make pycrypto optional and only install it in \*nix systems. (Thanks: [Irina Truong]).
* Add badge for PyPI version to README. (Thanks: [Shoma Suzuki]).
* Updated release script with a --dry-run and --confirm-steps option. (Thanks: [Irina Truong]).
* Adds support for PyMySQL 0.6.2 and above. This is useful for debian package builders. (Thanks: [Thomas Roten]).
* Disable click warning.

v1.4.0
======

Features
---------

* Add `source` command. This allows running sql statement from a file.

  eg:

  ```
  mycli> source filename.sql
  ```

* Added a config option to make the warning before destructive commands optional. (Thanks: [Daniel West](https://github.com/danieljwest))

  In the config file ~/.myclirc set `destructive_warning = False` which will
  disable the warning before running `DROP` commands.

* Add completion support for CHANGE TO and other master/slave commands. This is
  still preliminary and it will be enhanced in the future.

* Add custom styles to color the menus and toolbars.

* Upgrade `prompt_toolkit` to 0.46. (Thanks: [Jonathan Slenders])

  Multi-line queries are automatically indented.

Bug Fixes
----------

* Fix keyword completion after the `WHERE` clause.
* Add `\g` and `\G` as valid query terminators. Previously in multi-line mode
  ending a query with a `\G` wouldn't run the query. This is now fixed.

v1.3.0
======

Features
---------

* Add a new special command (\T) to change the table format on the fly. (Thanks: [Jonathan Bruno](https://github.com/brewneaux))
  eg:

  ```
  mycli> \T tsv
  ```

* Add `--defaults-group-suffix` to the command line. This lets the user specify
  a group to use in the my.cnf files. (Thanks: [Irina Truong](https://github.com/j-bennet))

  In the my.cnf file a user can specify credentials for different databases and
  invoke mycli with the group name to use the appropriate credentials.
  eg:

  ```
  # my.cnf
  [client]
  user   = 'root'
  socket = '/tmp/mysql.sock'
  pager = 'less -RXSF'
  database = 'account'

  [clientamjith]
  user     = 'amjith'
  database  = 'user_management'

  $ mycli --defaults-group-suffix=amjith   # uses the [clientamjith] section in my.cnf
  ```

* Add `--defaults-file` option to the command line. This allows specifying a
  `my.cnf` to use at launch. This also makes it play nice with mysql sandbox.

* Make `-p` and `--password` take the password in commandline. This makes mycli
  a drop in replacement for mysql.

v1.2.0
======

Features
---------

* Add support for wider completion menus in the config file.

  Add `wider_completion_menu = True` in the config file (~/.myclirc) to enable this feature.

Bug Fixes
---------

* Prevent Ctrl-C from quitting mycli while the pager is active.
* Refresh auto-completions after the database is changed via a CONNECT command.

Internal Changes
-----------------

* Upgrade `prompt_toolkit` dependency version to 0.45.
* Added Travis CI to run the tests automatically.

v1.1.1
======

Bug Fixes
----------

* Change dictionary comprehension used in mycnf reader to list comprehension to make it compatible with Python 2.6.

v1.1.0
======

Features
---------

* Fuzzy completion is now case-insensitive. (Thanks: [bjarnagin](https://github.com/bjarnagin))
* Added new-line (`\n`) to the list of special characters to use in prompt. (Thanks: [brewneaux](https://github.com/brewneaux))
* Honor the `pager` setting in my.cnf files. (Thanks: [Irina Truong](https://github.com/j-bennet))

Bug Fixes
----------

* Fix a crashing bug in completion engine for cross joins.
* Make `<null>` value consistent between tabular and vertical output.

Internal Changes
-----------------

* Changed pymysql version to be greater than 0.6.6.
* Upgrade `prompt_toolkit` version to 0.42. (Thanks: [Yasuhiro Matsumoto](https://github.com/mattn))
* Removed the explicit dependency on six.

2015/06/10
===========

Features
---------

* Customizable prompt. (Thanks [Steve Robbins](https://github.com/steverobbins))
* Make `\G` formatting to behave more like mysql.

Bug Fixes
----------

* Formatting issue in \G for really long column values.

2015/06/07
===========

Features
---------

* Upgrade `prompt_toolkit` to 0.38. This improves the performance of pasting long queries.
* Add support for reading my.cnf files.
* Add editor command \e.
* Replace ConfigParser with ConfigObj.
* Add \dt to show all tables.
* Add fuzzy completion for table names and column names.
* Automatically reconnect when connection is lost to the database.

Bug Fixes
----------

* Fix a bug with reconnect failure.
* Fix the issue with `use` command not changing the prompt.
* Fix the issue where `\\r` shortcut was not recognized.

2015/05/24
==========

Features
---------

* Add support for connecting via socket.
* Add completion for SQL functions.
* Add completion support for SHOW statements.
* Made the timing of sql statements human friendly.
* Automatically prompt for a password if needed.

Bug Fixes
----------

* Fixed the installation issues with PyMySQL dependency on case-sensitive file systems.

[Amjith Ramanujam]: https://blog.amjith.com
[Artem Bezsmertnyi]: https://github.com/mrdeathless
[BuonOmo]: https://github.com/BuonOmo
[Daniel West]: https://github.com/danieljwest
[Dick Marinus]: https://github.com/meeuw
[François Pietka]: https://github.com/fpietka
[Frederic Aoustin]: https://github.com/fraoustin
[Georgy Frolov]: https://github.com/pasenor
[Irina Truong]: https://github.com/j-bennet
[Jonathan Slenders]: https://github.com/jonathanslenders
[laixintao]: https://github.com/laixintao
[Martijn Engler]: https://github.com/martijnengler
[Matheus Rosa]:  https://github.com/mdsrosa
[Mikhail Borisov]: https://github.com/borman
[mtorromeo]: https://github.com/mtorromeo
[mwcm]: https://github.com/mwcm
[Phil Cohen]: https://github.com/phlipper
[Scrappy Soft]: https://github.com/scrappysoft
[Shoma Suzuki]: https://github.com/shoma
[spacewander]: https://github.com/spacewander
[Terseus]: https://github.com/Terseus
[Thomas Roten]: https://github.com/tsroten
[xeron]: https://github.com/xeron
[Zach DeCook]: https://zachdecook.com
[Will Wang]: https://github.com/willww64
