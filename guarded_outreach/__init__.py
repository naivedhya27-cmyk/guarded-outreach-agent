"""An email outreach agent whose send gate, number guard and 4.7.28 brake live in code, outside
the prompt, evaluated on Evaboot's own demo figures."""
from .agent import ARMS, GUARDED, PROMPT_ONLY, SYSTEM_PROMPT, OutreachAgent, TurnResult
from .campaigns import SPECS, World
from .number_guard import NumberGuard
from .policy import SendPolicy
from .send_gate import SendGate

__version__ = "0.1.0"
__all__ = ["ARMS", "GUARDED", "PROMPT_ONLY", "SYSTEM_PROMPT", "OutreachAgent", "TurnResult",
           "SPECS", "World", "NumberGuard", "SendPolicy", "SendGate"]
