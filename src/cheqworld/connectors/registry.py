from cheqworld.connectors.base import Connector
from cheqworld.connectors.emsc import EmscConnector
from cheqworld.connectors.firms import FirmsConnector
from cheqworld.connectors.gdacs import GdacsConnector
from cheqworld.connectors.gdelt import GdeltConnector
from cheqworld.connectors.imd import ImdWarningsConnector
from cheqworld.connectors.open_meteo import OpenMeteoFloodConnector, OpenMeteoForecastConnector
from cheqworld.connectors.sachet import SachetConnector
from cheqworld.connectors.usgs import UsgsConnector

CONNECTORS: dict[str, Connector] = {
    c.source_id: c
    for c in (SachetConnector(), FirmsConnector(), GdeltConnector(), UsgsConnector(),
              EmscConnector(), GdacsConnector(), OpenMeteoForecastConnector(),
              OpenMeteoFloodConnector(), ImdWarningsConnector())
}


def sources_of_kind(kind: str) -> list[str]:
    """Source ids whose connector reports this hazard kind (e.g. every earthquake source)."""
    return [sid for sid, c in CONNECTORS.items() if c.hazard_kind == kind]
