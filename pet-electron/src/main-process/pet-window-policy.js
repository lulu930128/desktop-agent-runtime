const PET_ALWAYS_ON_TOP_LEVEL = "screen-saver";

function resolvePetWindowPolicy({ mode, petAlwaysOnTop = true }) {
  if (mode === "pet") {
    return {
      mode: petAlwaysOnTop ? "pet-topmost" : "pet-normal",
      focusable: false,
      alwaysOnTop: petAlwaysOnTop,
      alwaysOnTopLevel: petAlwaysOnTop ? PET_ALWAYS_ON_TOP_LEVEL : "normal",
      visibleOnAllWorkspaces: true,
      visibleOnFullScreen: true,
      skipTaskbar: true,
      moveTopOnShow: petAlwaysOnTop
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
