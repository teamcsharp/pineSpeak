## Where the firmware comes from

The pendant is a ReSpeaker Clip by Seeed Studio. Its firmware is open source ([Seeed-Studio/reSpeaker_Clip](https://github.com/Seeed-Studio/reSpeaker_Clip)). Ours is that code, version 1.0.0, with the changes listed in this changelog.

- **Processor:** Nordic nRF5340 with two cores. One runs the application, the other the Bluetooth radio.
- **System:** Zephyr, with Nordic's nRF Connect SDK 3.3.0.
- **Program:** `applications/clip` in the source folder. The button driver is in `drivers/input`.

## How it is put together

1. Spark holds everything in `runtime/firmware-build`: the SDK, the compiler (Zephyr SDK 0.17.0), and one folder for each version with its source.
2. `build.sh` in that folder builds both cores with `west build` for the board `clip/nrf5340/cpuapp`, and signs them.
3. The result is `build/dfu_application.zip`, about 1.1 MB, with one image for each core.
4. The pendant stands in its dock on this computer and is switched to USB (`AT+USB=on`). `clip.dfu.exe` then writes both images in about 90 seconds. Recordings and settings stay.

There is no automatic way back. An older version is installed the same way as a new one.
