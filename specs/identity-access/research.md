
## R032 names the real forwarding paths

The rows named `fleet.call` entering `call_fleet_tool` and a `child_mounts.py` attachment. The served
`fleet.call` reaches a connector through the gateway and the child transport, which already holds the
per-child bearer resolution; the direct `call_fleet_tool` serves tools that call a delegate by name.
Both paths now carry the audience-bound credential: `call_fleet_tool` refuses with no actor before any
network I/O, and a child that declares `forward_credential: true` receives its own audience through the
same helper. The served proof enters `call_fleet_tool` once per server and checks each recorded bearer.
