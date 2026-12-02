# Validation results 2023-01-11 (task 12)

Exported from the stored ValidationRecords by `python -m eventweft.validation.export`. Nothing here is recomputed or
interpreted. `manifest.json` ties every file to its ValidationRecord, the two frozen runs it compares, and the SHA-256
of the record's results file. The test `test_validation_export.py` regenerates this bundle from the records and requires
identical bytes.

Metrics (design section 8.1): `raw_min_*` is `total excess departure delay minutes`; `per_departure_min_*` is
`excess departure delay minutes per scheduled departure` (denominator: all scheduled departures, cancelled and diverted
flights included). `D` is the incident day minus the control mean, `M` is S_outage minus S_no_outage, `E = M - D`,
`R = D - M`, and `percentage_error = E / D` only where |D| exceeds the configured minimum (empty otherwise). An empty
cell is undefined, never zero. `control_min` and `control_max` are the control band. Counts are, in order:
scheduled, cancelled, operated, diverted, missing, eligible.

Each file holds two treatments of flights whose aircraft position is unknown: `included` (all eligible flights) and
`excluded` (those flights removed from every numerator; denominators and counts unchanged).

A recovery hour that never occurred is written "not recovered within summary window".
