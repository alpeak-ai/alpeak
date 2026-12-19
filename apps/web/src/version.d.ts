/** The web build's semantic version, from the repo-root VERSION file (vite.config.ts). */
declare const __APP_VERSION__: string

/** The native shell a native build was made for (scripts/native-inputs.mjs); empty on the web. */
declare const __NATIVE_SHELL__: string
/** The public key live updates must be signed with (app-updates.json), '' for none. */
declare const __UPDATE_KEY__: string
