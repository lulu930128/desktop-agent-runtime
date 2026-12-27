const PET_ALWAYS_ON_TOP_LEVEL = "screen-saver";

function resolvePetWindowPolicy({ mode, petAlwaysOnTop = true, petGameMode = false }) {
  if (mode === "pet") {
    // Keep the actor's saved preference when yielding the fullscreen layer.
    const top = petAlwaysOnTop && !petGameMode;
    return {
      mode: petGameMode ? "pet-game" : top ? "pet-topmost" : "pet-normal",
      focusable: false,
      alwaysOnTop: top,
      alwaysOnTopLevel: top ? PET_ALWAYS_ON_TOP_LEVEL : "normal",
      visibleOnAllWorkspaces: !petGameMode,
      visibleOnFullScreen: !petGameMode,
      skipTaskbar: true,
      moveTopOnShow: top
    };
  }

  return {
    mode: "window-normal",
    focusable: true,
    alwaysOnTop: false,
    alwaysOnTopLevel: "normal",
    visibleOnAllWorkspaces: false,
    visibleOnFullScreen: false,
    skipTaskbar: true,
    moveTopOnShow: false
  };
}

module.exports = {
  PET_ALWAYS_ON_TOP_LEVEL,
  resolvePetWindowPolicy
};
