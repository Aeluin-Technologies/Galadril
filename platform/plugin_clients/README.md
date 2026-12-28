# Plugin SDK clients

Install this distribution only for connector workloads admitted by the operator.
The default package exposes Gateway instance and ingestion clients. The
`credentials` extra supports the authenticated login adapter. The `mcp` extra
exposes delegated calls and provider interfaces from the shared MCP library.
Keep these clients outside proposal workers. A client installation supplies no
tenant authority, account secret, endpoint or grant.

Runtime 0.2 retains the previous Python imports and class identities. Use
`galadril_plugin_clients` for newly packaged services. The host still owns
discovery, quarantine, approval, effect authorization and worker supervision.
