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

## history search preview highlighting

When syntax highlighting with `pygmentize` is enabled for history search previews,
the colors do not match the user's preferences in `~/.myclirc`.

## favorite queries

Favorite queries are triple-quoted on save in `~/.myclirc`.  Single-line queries
without `#`, leading quotes, or leading/trailing whitespace can be stored
unquoted when they contain both triple-quote delimiters, but queries with both
delimiters that are multiline (including Unicode line separators) or contain
`#`, leading quotes, or leading/trailing whitespace still fail.
