import { useState, type ComponentProps } from "react";

/**
 * A number field that can be emptied and typed into. What is typed stays as it is until the field is left;
 * `onChange` hears of it whenever it is a number, and may adjust it without disturbing the typing.
 */
export function NumberInput({
  value,
  onChange,
  ...rest
}: Omit<ComponentProps<"input">, "type" | "value" | "onChange"> & {
  value: number;
  onChange: (value: number) => void;
}) {
  const [typed, setTyped] = useState<string | null>(null);
  return (
    <input
      {...rest}
      type="number"
      value={typed ?? value}
      onChange={(e) => {
        setTyped(e.target.value);
        const number = e.target.valueAsNumber;
        if (!Number.isNaN(number)) onChange(number);
      }}
      onBlur={() => setTyped(null)}
    />
  );
}
