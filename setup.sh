#!/bin/zsh 

git config --global push.default current
git config --global pull.ff only

# cd ~/Workspace
# git clone https://github.com/balavishnuvj/dotfiles.git
# DOTFILE_LOCATION="${HOME}/Workspace/dotfiles"

# ZSH_PLUGIN_PATH=${ZSH_CUSTOM:-~/.oh-my-zsh/custom}/plugins
# echo "Cloning ZSH Plugins"
# git clone https://github.com/zsh-users/zsh-autosuggestions ${ZSH_PLUGIN_PATH}/zsh-autosuggestions

# echo "Adding common zshrc in base zshrc"
# echo "source ${DOTFILE_LOCATION}/common-zshrc" >> ${HOME}/.zshrc
# source "${HOME}/.zshrc"

# Install only into an unused shim path; never overwrite an existing Git shim.
recipes="${0:A:h}/scraps/recipes"
shim="$HOME/.local/bin/git"
existing_hooks=$(git config --global --get core.hooksPath || true)
if [[ -n "$existing_hooks" && "$existing_hooks" != "$recipes/git-hooks" ]]; then
  print -u2 "Existing global core.hooksPath: $existing_hooks; preserve and reconcile it first."
  exit 1
fi
if [[ ( -e "$shim" || -L "$shim" ) && "${shim:A}" != "$recipes/git" ]]; then
  print -u2 "Existing git shim: $shim; preserve and reconcile it first."
  exit 1
fi
mkdir -p "$HOME/.local/bin"
if [[ ! -L "$shim" ]]; then
  ln -s "$recipes/git" "$shim"
fi
git config --global core.hooksPath "$recipes/git-hooks"
