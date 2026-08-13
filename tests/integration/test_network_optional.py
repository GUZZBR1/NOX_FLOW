import os

import pytest

from noxflow_probe.metadata_probe import extract_info, summarize_info


@pytest.mark.network
def test_public_video_from_local_configuration() -> None:
    url = os.environ.get("NOXFLOW_TEST_VIDEO_URL")
    if not url:
        pytest.skip("defina NOXFLOW_TEST_VIDEO_URL para executar o teste de rede")
    assert summarize_info(extract_info(url))["id"]
