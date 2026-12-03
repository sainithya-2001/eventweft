---
title: EVENTWEFT
emoji: 🛫
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Replay and validation of the 2023-01-11 FAA ground stop
---

EVENTWEFT replays the nationwide US ground stop of 11 January 2023, after the FAA's NOTAM system failed, as a cascade
through airports and aircraft rotations, and checks the replay against what was observed. The **Overview** gives the
incident, its key sources and timeline, and the baseline result. **Evidence and Timeline** lists each claim with its
source and classification. **Dependency Network** shows the airports, the dependencies between them, and each
airport's flights and aircraft rotation chains. **Simulation and Validation** sets the observed excess departure delay
(D, from BTS on-time data against control days) beside the modelled excess (M, ground-stop run minus no-ground-stop
run) by hour, with the control band, the six flight cohort counts, the control-day decisions, the observed delay causes
and the modelled delay components shown separately, the record of every run with a re-run-and-verify control, and the
limitations. Every number carries its label (observed, modelled, attributed, not attributed or residual), and misses
are shown as prominently as matches. The runs are frozen: this Space rebuilds them at build time from the committed
frozen record, and the build fails unless every result is byte-identical to it. Source: [github.com/sainithya-2001/eventweft](https://github.com/sainithya-2001/eventweft).
