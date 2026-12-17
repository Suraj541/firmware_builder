import type { Board } from "../types/catalog";

/**
 * ESP Web Tools manifest. One merged image at offset 0 is enough for a full
 * flash: the ESP32/ESP8266 bootloader lives inside firmware.bin. `chipFamily`
 * must match esptool's CHIP_NAME exactly ("ESP32" / "ESP8266").
 */
export function espManifest(
  board: Board,
  binUrl: string,
  name: string,
  version: string,
): string {
  return JSON.stringify({
    name,
    version,
    new_install_prompt_erase: true,
    builds: [
      {
        chipFamily: board.chip_family,
        parts: [{ path: binUrl, offset: 0 }],
      },
    ],
  });
}
