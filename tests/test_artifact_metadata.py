"""Review only; no generated code execution or outbound calls."""
import pytest
from agents.review_policy import review_manifest

@pytest.mark.parametrize("file,language", [
    ("app/routes/items.py","sql"),
    ("database/schema.sql","python"),
    ("src/components/Items.tsx","python"),
])
def test_mismatched_language_metadata_is_rejected(file,language):
    with pytest.raises(ValueError,match="extension and declared language"):
        review_manifest([{"file_path":file,"language":language,"content":"inert synthetic text"}],( "app/routes/", "database/", "src/components/"))

@pytest.mark.parametrize("file,language", [("app/routes/items.py","python"),("database/schema.sql","sql"),("src/components/Items.tsx","typescript")])
def test_matching_artifact_metadata_preserves_digest(file,language):
    a=review_manifest([{"file_path":file,"language":language,"content":"inert synthetic text"}],("app/routes/","database/","src/components/"))[0]
    assert a["language"]==language and len(a["sha256"])==64
