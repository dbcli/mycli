# Security

## Security Non-goals

Mycli is merely a client, not a server, and does not need to run as a
privileged user.  Thus, many classes of security vulnerability do not apply.

Mycli can execute arbitrary SQL on a connected server, and via mycli-specific
features, also invoke arbitrary shell commands and Python code locally.
That's the sole purpose of the tool!

We make the assumption that the user is entirely responsible for vetting the
code the client sends or invokes, and that the user is responsible for safety
in every dimension.  The one feature which might be considered an exception to
that is the destructive query warning configured in `~/.myclirc`:

 * https://github.com/dbcli/mycli/blob/fb073b79dbdeb3dc74ba958d0fcd9f2d4a41b907/mycli/myclirc#L79-L90

While improvements to the destructive query warning are welcome, that feature
is only a best-effort backstop to catch such cases as a legitimately
authenticated user pasting a SQL statement into the wrong window.  It is
not meant to stop an attacker.

## Security Goals

However, mycli _does_ have access to database credentials.  We should assume
credentials are sensitive.  The code should treat credentials with care, and
furthermore our features and documentation should encourage best practices
for credential handling by users.

Mycli can also make encrypted connections to servers.  The SSL implementation
and configuration should be held to a high standard, with no surprising
behavior.  Encrypted connections are best practice, and thus should also be
encouraged by defaults and documentation.

## Reporting an Issue

If you have identified a security issue and want to help fix it, or just
report it, you have our thanks!

The best way to let us know is not to file a GitHub Issue, which is public.
Instead report it privately via

 * https://github.com/dbcli/mycli/security/advisories/new

If for any reason do not want to use the link above, you can also email a
maintainer at the addresses visible in the commit log.  Try either of

 * Amjith Ramanujam
 * Roland Walker

## Notes

Mycli has an open security advisory at

 * https://nvd.nist.gov/vuln/detail/cve-2023-44690

Our team considers the CVE to be a false positive.  There is some more detail
at

 * https://github.com/dbcli/mycli/issues/1131

In summary, mycli implements the ability to read obfuscated files saved by the
vendor client.  This is for compatibility only.  The shortcoming lies in the
vendor client, and we will continue to implement compatibility so long as that
helps the user.  Mycli's own documentation discourages using the obfuscated
files.

Formally disputing the CVE would be a great contribution.
