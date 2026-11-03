from cheqworld.connectors.base import Connector
from cheqworld.connectors.firms import FirmsConnector
from cheqworld.connectors.gdelt import GdeltConnector
from cheqworld.connectors.sachet import SachetConnector

CONNECTORS: dict[str, Connector] = {
    c.source_id: c for c in (SachetConnector(), FirmsConnector(), GdeltConnector())
}
