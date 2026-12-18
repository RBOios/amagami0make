#pragma once

#ifdef __cplusplus
extern "C" {
#endif

// Resolves the game folder (security-scoped bookmark or folder picker),
// prepares the sandbox project folder with symlinks and script overlay,
// sets AMAGAMI_PROJECT_PATH, and rewrites argv for the engine.
// Returns 0 on success.
int AmagamiShellPrepare(int *argc, char ***argv);

#ifdef __cplusplus
}
#endif
