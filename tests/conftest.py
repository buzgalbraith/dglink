from unittest import mock

import pytest
import synapseclient

## nf_data_portal.constants logs into Synapse at import time; stub it so tests run offline
synapseclient.login = mock.MagicMock(return_value=mock.MagicMock())


@pytest.fixture(autouse=True)
def studies_table(monkeypatch):
    """Empty NF studies table so tests never read ~/.dglink or query Synapse. Tests that need
    study names / summaries fill it in."""
    from dglink.portals.nf_data_portal import utils

    table = {}
    monkeypatch.setattr(utils, "_studies_table", lambda: table)
    return table


@pytest.fixture(autouse=True)
def investigator_orcids(monkeypatch):
    """Empty investigator name -> ORCID lookup, so tests never query the tools db. Tests that
    need ORCIDs fill it in (keys are slugified names)."""
    from dglink.portals.nf_data_portal import utils

    orcids = {}
    monkeypatch.setattr(utils, "_investigator_orcids", lambda: orcids)
    return orcids
