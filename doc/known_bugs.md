# Known Bugs

These are known bugs or limitations in mycli which it would be welcome to
fix.

## custom delimiters

A custom delimiter (query terminator) string may be set with the `/delimiter`
special command, but the custom delimiter is not respected in all parts of
mycli's code.

## completions after backtick

Completions after a backtick character are too exuberant.  Example:

```sql
SELECT `<tab>
```

will offer more completions than

```sql
SELECT <tab>
```

## Windows limitations

Mycli is only partially tested on Windows. Filename completion after `/source`
supports native Windows paths and mixed separators; other Windows-specific
limitations may remain.

## double-dash with shell redirections

The interpretation of `--` may not be consistent with `$|`.  The double-dahs
is inherently ambiguous, being either a SQL comment initiator, or a common
part of a shell command.  The rules for resolving the ambiguity should be
simple, and better documented.

## keyring support

If "Always Allow" is chosen on Mac, then all Python applications will have
access to the credential.

When making connections via a kubectl tunnel, the keyring is disabled, because
the Kubernetes context is not known.

## explorer

There is a trailing blank line in the explorer choices.

## prompt efficiency

The prompt and toolbar are updated more often than needed, even with caching.

## favorite queries

Favorite queries are triple-quoted on save in `~/.myclirc`.  If the text of the SQL
in the favorite query contains both possible triple-quote delimiters, this fails.

## warnings for destructive queries

By default, mycli attempts to warn the user before making a destructive query,
and prompts for confirmation when at the REPL.  But it is difficult to detect
what we define as a "destructive query" reliably when SQL statements are
complex.  And SQL can get quite complex!  Detection of such statements is
further complicated by excepting `UPDATE`s which are constrained by a `WHERE`
clause.

Therefore the destructive query warning feature is considered "best effort"
and so documented in the commentary to `~/.myclirc`.

Contributions to improve the destructive-query detection heuristics are always
welcome, though it is likely that the feature will continue to be considered
"best effort".
