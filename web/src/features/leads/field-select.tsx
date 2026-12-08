import { useId } from "react";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

/** Radix items cannot have an empty value, so an optional select's "none" choice uses this ID. */
const NONE = "__none__";

/**
 * A shared labelled shadcn select that keeps null/empty contract values distinct from Radix item IDs.
 *
 * An optional select offers its empty option ("Unknown") as a real choice. A required select does not: its empty
 * option's label becomes the placeholder, and an unanswered choice stays "" (Radix's placeholder state). Otherwise the
 * hidden native select would always hold a value and `required` could never block anything. The forms that use it are
 * `noValidate`, so the caller still checks the value on submit and passes the message back as `error`.
 */
export function FieldSelect({
  label,
  value,
  options,
  onChange,
  required = false,
  error,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
  required?: boolean;
  /** A validation message to show under the select; it also marks the select invalid for assistive technology. */
  error?: string;
}) {
  const id = useId();
  const errorId = `${id}-error`;
  const placeholder = required ? options.find((option) => !option.value)?.label : undefined;
  const items = required ? options.filter((option) => option.value) : options;
  return (
    <div className="grid gap-1 text-sm">
      <Label htmlFor={id}>{label}</Label>
      <Select
        required={required}
        value={required ? value : value || NONE}
        onValueChange={(next) => onChange(next === NONE ? "" : next)}
      >
        <SelectTrigger
          id={id}
          className="w-full"
          aria-required={required || undefined}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
        >
          <SelectValue placeholder={placeholder} />
        </SelectTrigger>
        <SelectContent>
          {items.map((option) => (
            <SelectItem key={option.value || NONE} value={option.value || NONE}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {error && (
        <span id={errorId} className="text-destructive">
          {error}
        </span>
      )}
    </div>
  );
}
