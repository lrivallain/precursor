import { usePickedSettings } from "./usePickedSettings";
import { pickUpdates } from "./updateSettings";

/** Updates tab: shown, never saved from here (Precursor Manager sets them). */
export function useUpdateSettings() {
  return usePickedSettings(pickUpdates, () => ({}));
}

export type UpdateSettingsState = ReturnType<typeof useUpdateSettings>;
