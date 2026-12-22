# A program with slots, and a fragment it owns: its shell aliases. The fragment comes
# and goes with git; a machine can cut it alone (`off = ["git/aliases"]`).
{ lib }:
{
  name = "git";
  kind = "program";
  description = "Git with the user's identity.";
  slots = {
    name = { scope = "user"; type = lib.types.str; description = "Commit author name."; };
    email = { scope = "user"; type = lib.types.str; description = "Commit author email."; };
    editor = { scope = "user"; type = lib.types.str; default = "nano"; description = "core.editor."; };
  };
  owns.aliases = { kind = "fragment"; into = "shell"; description = "Short git aliases."; };
}
