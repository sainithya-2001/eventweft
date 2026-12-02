"""Engine version. Bump it whenever engine behaviour changes, and say why here.

0.1.1: an activity that carries declared chain-break reasons gets chain_status `broken` even when it is the first
       activity of its unit (it was `chain_start`). Start times and delay components are unchanged.
0.1.0: first version.
"""

ENGINE_VERSION = "0.1.1"
