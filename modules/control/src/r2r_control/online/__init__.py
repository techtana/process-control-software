"""Online run-to-run control on the production line.

Needs Python 3.10 or newer and the shared records (``mfg_contracts``); install
with the ``online`` extra. The rest of ``r2r_control`` does not import this
package, so the offline toolkit still works without them.
"""

from .bridge import event_table_from_records
from .controller import (OUTPUT_SOURCES, ControllerConfig, OnlineControlError,
                         OnlineController, Recommendation)

__all__ = ["OUTPUT_SOURCES", "ControllerConfig", "OnlineControlError", "OnlineController",
           "Recommendation", "event_table_from_records"]
