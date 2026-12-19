# Peripheral Contracts Probe (Phase 2)

Deterministic white-box L2 probe (`org.westlake.probe.peripheral`) exercising
full-feature Android peripheral & interaction contracts inside an installed app:

1. `cam2:enumerate-and-characteristics` — `CameraManager.getCameraIdList()` & `SCALER_STREAM_CONFIGURATION_MAP`
2. `cam2:open-and-preview-frame` — `CameraManager.openCamera()` + `CameraCaptureSession` + `ImageReader(YUV_420_888)` live frame arrival
3. `audio:record-init-and-read` — `AudioRecord(MIC, 16kHz, MONO, PCM_16BIT)` initialization and PCM read
4. `media:encoder-h264-roundtrip` — `MediaCodec.createEncoderByType("video/avc")` 320x240 buffer encode round-trip
5. `loc:manager-providers` — `LocationManager` providers & enabled state
6. `sensor:list-and-accel-event` — `SensorManager.getSensorList(TYPE_ALL)` + live `TYPE_ACCELEROMETER` event delivery
7. `ime:insets-and-utf8-clipboard` — `InputMethodManager`, `WindowInsets`, and UTF-8 Chinese+English `ClipboardManager` round-trip
8. `storage:mediastore-and-extfiles` — `MediaStore.Images.Media` query + app-scoped external storage read/write

Build with `probes/peripheral-contracts/build.sh`.
