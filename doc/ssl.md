# SSL

By default (`--ssl-mode=auto`), mycli encrypts TCP/IP connections when the server supports it, and falls back to cleartext when it doesn't. The certificate of the server is not checked, so self-signed certificates and servers without SSL work without any option.

## Requiring SSL

`--ssl-mode=on` gives an error instead of falling back to cleartext. It still doesn't check who the server is.

## Checking the server

| Options | What is checked |
|---|---|
| none | nothing |
| `--ssl-ca` or `--ssl-capath` | the certificate is signed by that CA |
| `--ssl-verify-server-cert` | the certificate is signed by a CA of the system, and is for the host name you connect to |
| both | the certificate is signed by that CA, and is for the host name you connect to |

To make this permanent, set `default_ssl_ca`, `default_ssl_capath` or `default_ssl_verify_server_cert` in `~/.myclirc`. In a DSN, use `ssl_ca`, `ssl_capath` or `ssl_verify_server_cert`.

With `--ssl-verify-server-cert`, some connections give an error that work without it:

* **A self-signed certificate, or one from a private CA.** Give the certificate of the CA with `--ssl-ca`. For a self-signed certificate, that is the certificate itself:

  ```bash
  mycli -h db.example.com --ssl-ca=/path/to/ca.pem --ssl-verify-server-cert
  ```

  If the certificate doesn't have the host name you connect to, use `--ssl-ca` without `--ssl-verify-server-cert`.
* **A server without SSL.** There is nothing to verify, so mycli doesn't fall back to cleartext over TCP/IP. If you verify by default in `~/.myclirc`, connect to such a server with `--ssl-mode=off`.
* **A tunnel, such as `--ssh-jump`.** mycli compares the certificate with the local end of the tunnel, not with the name of the server. Use `--ssl-ca` without `--ssl-verify-server-cert` to check at least the CA.

Local sockets don't use SSL in `auto` mode, so nothing is checked there.
