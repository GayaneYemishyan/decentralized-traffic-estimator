## Known limits
- Rejecting stale or replayed envelopes does not stop an attacker who rotates fresh libp2p peer IDs, since libp2p identities are free to generate. Enforcing a peer allowlist or admission rule is the proper mitigation and remains a team decision.
- Peer admission is open, because libp2p identities are free.
- The ledger grows with fresh peer traffic.
- After a Python restart the bridge replays its buffer, so some messages count as stale or duplicate.
- Detect mode uses one counting region.
- The smoother ignores a lower seq, so a CV process that restarts on its own would be ignored until seq catches up. In the container the generator and microservice share one lifetime, so this doesn't bite.