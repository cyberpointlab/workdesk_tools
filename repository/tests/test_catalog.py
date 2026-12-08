import pytest

from repository.catalog import CatalogError, categories, load, parse
from repository.model import METHODS


def test_shipped_catalog_is_valid():
    tools = load()
    assert len(tools) > 150
    assert len({t.id for t in tools}) == len(tools)
    for t in tools:
        assert t.method in METHODS
        assert t.description and not t.description.endswith(".")
        assert t.method == "manual" or t.package
        assert t.commands or t.method == "apt"
    assert "Web" in categories(tools)
    assert any(t.recommended for t in tools)


def test_default_command_is_the_tool_name(tools):
    by_id = {t.id: t for t in tools}
    assert by_id["nuclei"].commands == ("nuclei",)
    assert by_id["scapy"].commands == ()
    assert categories(tools) == ["Web", "Audit", "Basics"]


@pytest.mark.parametrize("text, fragment", [
    ('[K.a]\ndescription="x"\nmethod="brew"\npackage="a"', "method"),
    ('[K.a]\nmethod="apt"\npackage="a"', "description"),
    ('[K.a]\ndescription="x"\nmethod="apt"', "package"),
    ('[K.a]\ndescription="x"\nmethod="apt"\npackage="a"\ncolour="blue"', "unknown"),
    ('[K.a]\ndescription="x"\nmethod="pipx"\npackage="a"\nbin=[]', "empty bin"),
    ('[K.a]\ndescription="x"\nmethod="apt"\npackage="a"\n[L.a]\ndescription="y"\nmethod="apt"\npackage="a"', "twice"),
    ('[K.a\ndescription=', "TOML"),
])
def test_invalid_entry_is_rejected(text, fragment):
    with pytest.raises(CatalogError, match=fragment):
        parse(text)
