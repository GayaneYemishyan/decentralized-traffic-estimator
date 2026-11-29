# decentralized-traffic-estimator


## Known limits
- Rejecting stale or replayed envelopes does not stop an attacker who rotates fresh libp2p peer IDs, since libp2p identities are free to generate. Enforcing a peer allowlist or admission rule is the proper mitigation and remains a team decision.