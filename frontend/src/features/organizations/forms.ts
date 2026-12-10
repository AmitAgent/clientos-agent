import type { FieldValues, Path, UseFormSetError } from "react-hook-form";

import { ApiRequestError } from "@/features/organizations/client";

/** Puts server errors next to their fields; anything unmapped goes to the form-level message. */
export function applyServerError<T extends FieldValues>(
  error: unknown,
  setError: UseFormSetError<T>,
  fields: readonly string[],
  setFormError: (message: string | null) => void,
) {
  if (!(error instanceof ApiRequestError)) {
    setFormError("Something went wrong. Please try again.");
    return;
  }
  let mapped = 0;
  for (const [field, message] of Object.entries(error.fieldErrors)) {
    if (fields.includes(field)) {
      setError(field as Path<T>, { type: "server", message });
      mapped += 1;
    }
  }
  setFormError(mapped === 0 ? error.message : null);
}

/** Blank strings become null (clears the field on PATCH, is omitted on create). */
export function blankToNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
}
