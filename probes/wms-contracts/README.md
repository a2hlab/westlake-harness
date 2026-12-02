# wms-contracts

Layer 2 white-box probe verifying the **Bridge × WMS Route-C convergence specification**
(W4-01a/b overlay fail-closed `W-17c`, W4-04 `VirtualDisplay` truthful T5 behavior, and
W3-01..09 approved T4 residuals without lying stubs or crashes).

## Contracts verified
- `wms:w4-01-overlay-failclosed` — `Settings.canDrawOverlays()` must be `false` and `addView(TYPE_APPLICATION_OVERLAY)` must fail closed without permission/grant.
- `wms:w4-04-virtual-display-truthful` — `createVirtualDisplay` must either return a truthful unsupported/null/exception (T5 No-Go) or a real display with `displayId > 0` (never a lying stub).
- `wms:w3-01-toast-foreground-safe` — foreground `Toast.makeText` + `show` + `cancel` succeeds without crash.
- `wms:w3-03-window-context-truthful` — `createWindowContext(TYPE_APPLICATION_OVERLAY, null)` either succeeds cleanly or throws truthfully.
- `wms:w3-05-display-hash-truthful` — `display_hash` service is truthfully absent or non-crashing.
- `wms:w3-06-keyguard-readonly-safe` — `KeyguardManager.isKeyguardLocked()` / `isDeviceSecure()` work cleanly.
- `wms:w3-07-gesture-exclusion-safe` — `setSystemGestureExclusionRects` degrades cleanly without crashing.
- `wms:w3-09-custom-transition-safe` — `ActivityOptions.makeCustomAnimation` returns a valid bundle without crashing.
