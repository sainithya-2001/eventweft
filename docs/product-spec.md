# EVENTWEFT — v0.1 Product & Engineering Specification

**Project:** EVENTWEFT  
**Tagline:** From one event to an entire world of consequences.  
**Version:** 0.1  
**Initial use case:** Historical replay of the January 11, 2023 FAA NOTAM ground stop  
**Development approach:** Solo developer, AI-assisted implementation, end-to-end vertical slice

---

## 1. Product vision

EVENTWEFT transforms fragmented information about real-world incidents into evidence-grounded, interconnected models that people can investigate, simulate, and experiment with.

The platform combines three disciplines:

1. **Document intelligence:** Extract useful information from reports, documents, and datasets.
2. **Network science:** Connect entities and dependencies to reveal how disruptions can propagate.
3. **Computational simulation:** Model how disruptions develop over time and compare simulated outcomes with historical observations.

The objective is not simply to display information or generate AI explanations. EVENTWEFT should let users inspect the evidence, understand the relationships, run reproducible simulations, and explore alternative scenarios.

## 2. v0.1 objective

Build one complete, working incident investigation and simulation pipeline using the January 11, 2023 FAA NOTAM ground stop.

A user must be able to:

1. Open the historical incident.
2. Inspect its evidence and timeline.
3. Explore a network of airports, flights, and aircraft.
4. Run a deterministic simulation of the disruption.
5. Compare the simulated outcomes with observed historical data.
6. Inspect discrepancies and understand the model's limitations.

The first release prioritizes a functioning, explainable system over feature breadth.

## 3. Target users

Initial target users:

- Infrastructure risk analysts.
- Incident researchers.
- Emergency preparedness and resilience professionals.
- Critical infrastructure and transportation analysts.

Their central problem is that incident information, system dependencies, and operational consequences are often separated across different sources and tools.

EVENTWEFT aims to bring these pieces into one inspectable workflow.

## 4. v0.1 scope

### Included

**Incident intelligence**
- One historical incident.
- Manually curated evidence records.
- Source references and supporting passages.
- Timeline events and incident metadata.

**Dependency network**
- Airport entities.
- Flight entities.
- Aircraft entities.
- Aircraft rotation relationships.
- Airport departure capacity relationships.

**Simulation**
- Deterministic, time-stepped or discrete-event simulation.
- Ground-stop disruption as the initial shock.
- Aircraft rotation delay propagation.
- Airport departure capacity constraints.
- Recovery behaviour.

**Historical validation**
- Simulated incident-day scenario.
- Simulated no-ground-stop baseline.
- Observed incident-day metrics.
- Comparable Wednesday baseline metrics.
- Aggregate comparison and error reporting.

**Interface**
- Incident overview.
- Evidence and timeline panel.
- Interactive dependency graph.
- Simulation controls.
- Observed-versus-simulated comparison panel.

### Excluded from v0.1

- Automated AI evidence extraction.
- Live incident monitoring.
- Real-time alerts.
- Predictive cancellation modelling.
- Probabilistic or Monte Carlo simulation.
- Advanced geospatial visualisation.
- Electricity-grid simulation.
- Automated intervention recommendations.
- Claims of guaranteed real-world predictive accuracy.

These are future capabilities, not prerequisites for the first working release.

## 5. Core data model

The architecture must be domain-agnostic. Aviation-specific concepts should be represented through configurable entity types, dependency types, and simulation rules.

Initial entities:

- **Incident:** The event being investigated.
- **Source:** A document, dataset, report, or other information source.
- **Evidence:** A claim or observation supported by a source.
- **Entity:** A real-world object or organisation.
- **Dependency:** A relationship between entities.
- **TimelineEvent:** An event with a timestamp and associated entities.
- **ModelParameter:** A configurable simulation assumption or parameter.
- **Scenario:** A set of conditions for a simulation.
- **SimulationRun:** A reproducible execution of a scenario.
- **ValidationRecord:** A comparison between model outputs and observations.

Every evidence record should support:

- Source identifier.
- Supporting passage or dataset reference.
- Relevant timestamp, where available.
- Associated entities.
- Claim classification.
- Confidence or uncertainty information.
- Human review status.

Claim classifications:

- Confirmed.
- Reported.
- Inferred.
- Assumed.
- Hypothetical.

A model-generated result must never be presented as a historical observation.

## 6. Aviation model

Initial entity types:

- Airport.
- Flight.
- Aircraft.

Initial dependency types:

**Aircraft rotation**
- A subsequent flight depends on the availability of the aircraft operating an earlier flight.
- Delays to an earlier operation may affect the aircraft's subsequent availability.

**Airport departure capacity**
- Departures are constrained by configured airport capacity.
- Excess demand may create queues and additional departure delays.

The model must keep these relationships explicit and inspectable.

Aviation-specific rules must live in configuration or domain-specific modules, not be embedded throughout the general simulation engine.

## 7. Historical validation methodology

The historical replay must distinguish between the modelled effect and the observed effect.

### A. Modelled effect

Run two simulations using the same initial conditions, schedule, parameters, and deterministic configuration:

- Scenario 1: Ground-stop disruption applied.
- Scenario 2: No-ground-stop baseline.

Calculate:

**Modelled effect = Simulated outage scenario − Simulated no-outage scenario**

### B. Observed effect

Compare January 11, 2023 against a baseline of comparable Wednesdays.

Initial candidate comparison dates:

- January 4, 2023.
- January 18, 2023.
- January 25, 2023.
- February 1, 2023.

These are candidate controls, not automatically valid controls. Inspect weather, unusual operations, and other disruptions. Record why any date is retained, flagged, or excluded.

Use equivalent airport-hour windows when calculating comparisons.

Calculate:

**Observed excess = Actual January 11 outcome − Comparable-day baseline**

### C. Validation error

**Validation error = Modelled effect − Observed excess**

Report the modelled and observed values side by side. Do not imply that a small difference proves causal accuracy.

### D. Metrics

Evaluate aggregate results, not individual-flight causal claims.

Initial metrics:

- `total excess departure delay minutes`.
- `excess departure delay minutes per scheduled departure`. This is a system-level delay-burden metric: excess delay minutes divided by all scheduled departures, including cancelled flights. It is not the average delay among operated flights.
- Counts of scheduled departures, operated departures, cancellations, diversions, flights missing required data, and eligible flights, shown with every metric so exclusions are visible.
- Departure delay by airport and hour.
- Peak delay timing.
- Recovery profile.
- Difference between modelled and observed excess delay.
- Percentage error where the denominator makes that meaningful.

### E. Delay cause categories

Keep recorded BTS delay categories distinct:

- National Airspace System.
- Late-arriving aircraft.
- Weather.
- Carrier.
- Security.

NAS and late-arriving-aircraft categories are shown in v0.1 as observed diagnostics only. They are not compared numerically with modelled delay components, because BTS cause codes describe arrival delay and v0.1 validates departure delay. A numerical late-arriving-aircraft contribution and any causal attribution are deferred until a defensible method is defined and reviewed. Weather, carrier, and security delays must be reported separately rather than automatically attributed to the ground stop.

These categories are not perfect causal labels. In particular, a late-arriving-aircraft code does not prove that every such delay originated with the ground stop.

### F. Cancellation treatment

Use **observed cancellations as fixed operational inputs**.

The v0.1 model simulates delays; it does not predict which flights airlines would cancel.

Cancelled flights must be consistently excluded from the operated schedule so the simulation does not allow an aircraft to perform a flight that did not occur. The treatment of subsequent aircraft availability must be explicit and documented.

Report observed cancellations separately from simulated delay outcomes.

### G. Data limitations

Document that BTS flight-level data represents reporting carriers and covered domestic operations, not every flight or all global aviation activity.

Do not claim individual-flight causal attribution.

### H. Parameter freeze

Estimate and configure model parameters using pre-incident information wherever possible.

Before examining incident-day validation outcomes:

- Freeze the model configuration.
- Record its version and configuration hash.
- Record dataset versions.
- Commit the configuration to version control.
- Record the simulation run timestamp and model version.

Do not silently tune parameters against the incident-day results and then present the same results as independent validation.

### I. Time handling

- Convert source timestamps into timezone-aware UTC during ingestion.
- Preserve original timestamps and source timezone information.
- Convert FAA Eastern timestamps correctly.
- Convert BTS local airport times using the relevant airport timezone.
- Store and compare event timestamps in UTC.

## 8. Simulation engine requirements

Use SimPy for the initial discrete-event simulation.

The engine must support:

- Configurable entities and dependencies.
- Time-aware events.
- Capacity constraints.
- Delays and propagation.
- State changes.
- Recovery.
- Reproducible runs.
- Scenario comparison.

The language model may help interpret evidence, explain model outputs, or describe assumptions. It must not invent simulation calculations or numerical results.

Every simulation run must record:

- Scenario identifier.
- Initial conditions.
- Model version.
- Model parameters.
- Dataset version.
- Random seed, if applicable.
- Execution timestamp.
- Outputs.
- Limitations and assumptions.

## 9. Technical architecture

Initial stack:

**Frontend**
- Next.js.
- React.
- TypeScript.
- React Flow for dependency network visualisation.

**Backend**
- Python.
- FastAPI.
- NetworkX for graph operations.
- SimPy for simulation.

**Database**
- PostgreSQL.
- PostGIS reserved for future geospatial capabilities.

**Testing**
- Pytest.
- Hypothesis for property-based tests.

The frontend should communicate with the backend through documented API endpoints. Keep simulation logic outside the frontend.

## 10. Testing requirements

Initial automated tests:

1. Identical deterministic inputs produce identical outputs.
2. Simulated delays cannot be negative.
3. Branching a scenario cannot mutate the baseline scenario.
4. Every dependency references valid entities.
5. Every evidence-backed claim references a valid source.
6. All stored event timestamps are timezone-aware UTC.
7. A simulation run records its model version and parameters.
8. Cancelled flights are not operated by the simulation.
9. Capacity constraints are respected.
10. Simulation outputs can be reproduced from recorded inputs.

Include unit tests for individual rules and integration tests for the complete historical replay.

## 11. Interface requirements

The first interface should contain four principal areas:

**Incident overview**
- Incident description.
- Date and source information.
- Key event timeline.

**Evidence explorer**
- Evidence claims.
- Supporting passages.
- Source references.
- Claim classifications.

**Dependency network**
- Airports, flights, and aircraft.
- Aircraft rotation relationships.
- Airport capacity relationships.
- Ability to inspect individual nodes and connections.

**Simulation and validation**
- Run the ground-stop scenario.
- Run the no-ground-stop baseline.
- Display observed and simulated metrics.
- Show differences and limitations.

The interface should make it obvious which information is observed, reported, inferred, assumed, or simulated.

## 12. Acceptance criteria

v0.1 is complete when:

- A user can open the January 11, 2023 incident.
- The incident contains manually curated, source-linked evidence.
- The timeline displays correctly ordered events.
- The dependency graph contains airports, flights, aircraft, and the two initial dependency types.
- The simulation runs successfully.
- The ground-stop and no-ground-stop scenarios can be compared.
- Observed historical metrics can be compared with simulated results.
- The validation methodology and limitations are visible.
- Simulation outputs are reproducible.
- Automated tests pass.
- The application can be demonstrated from beginning to end without developer intervention.

## 13. Development sequence

1. Repository and project structure.
2. Domain-agnostic data model.
3. Evidence and incident ingestion.
4. Aviation dataset ingestion and timezone normalisation.
5. Dependency graph construction.
6. Deterministic simulation engine.
7. Historical replay and validation calculations.
8. Frontend incident explorer.
9. Graph and comparison visualisations.
10. Integration testing and demonstration preparation.

Build a thin working version through every layer before polishing individual modules.

## 14. Longer-term product direction

After v0.1, expand in this order:

1. Butterfly Lab: branch and compare alternative scenarios.
2. AI evidence extraction using the existing evidence schema.
3. Reverse Butterfly: investigate consequences backwards and explore possible intervention points.
4. November 13, 2026 incident investigation using available evidence.
5. Geospatial visualisation.
6. Uncertainty and Monte Carlo simulation.
7. A second infrastructure domain, such as electricity.
8. Investigation report export.

The January 2023 historical replay is the initial validation exercise. Applying the model to a later incident is a new investigation, not independent validation of that later event.

---

**Guiding principle:** Every important result should be traceable to evidence, a documented assumption, or a reproducible computation. EVENTWEFT must show users not only what it concludes, but why.