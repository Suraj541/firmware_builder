"use client";

import { Chip, SilkLabel } from "@/components/ui";
import type { Board } from "@/types/catalog";

/**
 * Board chooser: a compact select (ESP32 models grouped first) plus the selected
 * board's pin capability, so the safety envelope is visible before wiring.
 */
export function BoardSelect({
  boards,
  value,
  onChange,
}: {
  boards: Record<string, Board>;
  value: string;
  onChange: (id: string) => void;
}) {
  const ids = Object.keys(boards);
  const esp32 = ids.filter((id) => boards[id]?.chip_family.startsWith("ESP32"));
  const other = ids.filter((id) => !boards[id]?.chip_family.startsWith("ESP32"));
  const board = boards[value];

  return (
    <div className="space-y-2">
      <label htmlFor="board-select" className="label-silk block">
        Target board
      </label>
      <select
        id="board-select"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="field font-mono"
      >
        <optgroup label={`Espressif ESP32 (${esp32.length})`}>
          {esp32.map((id) => (
            <option key={id} value={id}>
              {boards[id]?.name ?? id}
            </option>
          ))}
        </optgroup>
        {other.length > 0 && (
          <optgroup label="Other">
            {other.map((id) => (
              <option key={id} value={id}>
                {boards[id]?.name ?? id}
              </option>
            ))}
          </optgroup>
        )}
      </select>

      {board && (
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip tone="accent">{board.chip_family}</Chip>
          <Chip>{board.flash_size_mb ?? "?"} MB</Chip>
          <Chip>{board.safe_gpio.length} safe GPIO</Chip>
          {board.default_i2c && (
            <Chip>
              I²C {board.default_i2c.sda}/{board.default_i2c.scl}
            </Chip>
          )}
          <SilkLabel className="ml-auto">{board.board_id}</SilkLabel>
        </div>
      )}
    </div>
  );
}
