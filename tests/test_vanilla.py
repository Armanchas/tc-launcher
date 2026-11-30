"""The generated vanilla list (scripts/gen-vanilla.py -> tclauncher/vanilla.py)
that the pre-Play game-file check compares against. Pins its shape, so a hand
edit or a regeneration from a modded install fails here."""

from tclauncher.vanilla import VANILLA_EXE_XXH128, VANILLA_PAKS


def test_vanilla_list_is_the_seven_base_paks():
    assert len(VANILLA_PAKS) == 7
    assert "Prospect/Content/Paks/pakchunk0-WindowsNoEditor.pak" in VANILLA_PAKS
    assert all(p.startswith("Prospect/Content/Paks/pakchunk0") and p.endswith(".pak")
               and "\\" not in p for p in VANILLA_PAKS)
    assert all(isinstance(s, int) and s > 1_000_000_000 for s in VANILLA_PAKS.values())


def test_vanilla_exe_hash_is_pinned():
    assert VANILLA_EXE_XXH128 == "78cd182dce9d28520439a1ca90a41ae6"
