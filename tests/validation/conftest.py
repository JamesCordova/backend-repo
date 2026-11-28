import pytest
from cpf_support import load_manifest


@pytest.fixture(scope="session")
def manifest() -> dict[str, dict]:
    return load_manifest()
