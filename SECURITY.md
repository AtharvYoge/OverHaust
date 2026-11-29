# Security

## Threat model

OverHaust is a local-first tool. The person at the machine is the operator. The HTTP API is a local convenience in front of the same engine the CLI and MCP server call in-process.

The network attacker this release closes is anyone who can open a TCP connection to the API, including another user on the same LAN and a malicious web page that reaches a service bound to every interface. Browser requests are not trusted just because they come from localhost: a page can call `127.0.0.1` unless the request carries this installation's credential and a loopback `Host` header.

Out of scope for this credential: a process that can already read the operator's files, the token file, or the MCP stdio channel. That process does not need the API.

## Defaults

- The API binds `127.0.0.1`. Any other address is refused before the process listens. Plain HTTP plus a bearer token is not treated as a remote deployment.
- Every route except `GET /health` requires `Authorization: Bearer`. The token is the environment variable or `~/.overhaust/api_token`, created mode 0600 with `os.open`. A token file that is not mode 0600, or is a symlink, is refused. It is not in source control, URLs, frontend bundles, or error bodies.
- The web operator pastes the token into the UI. The browser keeps it in `sessionStorage` for that tab. It is not compiled into `apps/web/dist`.
- `GET /health` returns `status` and `timestamp` only.
- Project registration stores one resolved root. A later request that resolves somewhere else is rejected. Files reached through a symlink that leaves that root are not indexed.
- Responses send `Cache-Control: no-store`. Unexpected `Host` values are rejected. CORS allows the configured local origins and is not treated as authentication.

## Limitations

- The token file is readable by the operator's account. A local process running as that user can read it.
- `/docs` is available on loopback without the bearer token so a developer can open the schema. The host check still applies.
- MCP stdio and the CLI call the engine in-process. They do not present the HTTP token.
- The supported deployment is one operator on loopback. Remote access waits until the server can terminate TLS itself.
- Knowledge extraction does not treat stored text as instructions. Token counts are estimates.

## Reporting

See `docs/EXTERNAL_TESTING.md` for how to describe a defect. Do not include the API token or a database file.
