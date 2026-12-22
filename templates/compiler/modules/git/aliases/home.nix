# git's fragment inside the shell. Declared next to git, not in the shell's module.
{ ... }:
{
  home.shellAliases = { g = "git"; gs = "git status"; };
}
