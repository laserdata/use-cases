# use-cases

A curated collection of real-world use cases, reference architectures, and code examples for LaserData Cloud, Laser SDK, and Apache Iggy.

Each folder is one use case: the problem, runnable tests, the published results and how to run them yourself.

| Use case | What it shows |
|---|---|
| [bounded-memory-under-pressure](bounded-memory-under-pressure/) | Memory and CPU of the Laser Streams server and Laser SDK clients through a 7-million-record consumer backlog, a 60-second server outage and restarts, measured on Google Cloud VMs |
| [bounded-memory-larger-volume](bounded-memory-larger-volume/) | Memory of the Laser Streams server and Laser SDK clients through a 7-million-record backlog, a network outage and a server restart, on a 3-node LaserData Cloud cluster |
| [dual-writes-outbox](dual-writes-outbox/) | One stored event for every saved order (transactional outbox) through relay and application crashes and network drops |
| [edge-store-and-forward](edge-store-and-forward/) | Every edge record kept and delivered in order through an uplink outage |
| [usage-metering-audit](usage-metering-audit/) | A usage meter that bills to the unit through re-sends and restarts |
| [fraud-feature-streams](fraud-feature-streams/) | Fraud-decision latency through a payment burst and a full history backfill |
| [stopped-consumers-offsets-disk](stopped-consumers-offsets-disk/) | Every unread record kept through a two-hour consumer stop, resumed at the stored offset |
| [live-event-fanout](live-event-fanout/) | Live updates delivered in order to 200 readers through spikes and a reconnect wave |
| [bid-stream-ingest](bid-stream-ingest/) | Bid replies inside a 100 ms auction deadline through a traffic peak |
| [engagement-triggers](engagement-triggers/) | App events turned into offers and push notifications within a second |
| [location-dispatch-eta](location-dispatch-eta/) | Every driver ping delivered to dispatch in order through rush hour and a dispatch restart |
| [inventory-pricing-status](inventory-pricing-status/) | Stock, price and order-status views kept current through a sale-day spike and view rebuilds |
