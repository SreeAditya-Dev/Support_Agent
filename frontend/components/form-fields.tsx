"use client";

import * as React from "react";

import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

type TextFieldProps = Omit<React.ComponentProps<typeof Input>, "id"> & {
  id: string;
  label: React.ReactNode;
  description?: React.ReactNode;
  optional?: boolean;
};

export function TextField({
  id,
  label,
  description,
  optional,
  ...props
}: TextFieldProps) {
  return (
    <Field>
      <FieldLabel htmlFor={id}>
        {label}
        {optional && (
          <span className="font-normal text-muted-foreground">(optional)</span>
        )}
      </FieldLabel>
      <Input id={id} {...props} />
      {description && <FieldDescription>{description}</FieldDescription>}
    </Field>
  );
}

type TextareaFieldProps = Omit<React.ComponentProps<typeof Textarea>, "id"> & {
  id: string;
  label: React.ReactNode;
  description?: React.ReactNode;
  optional?: boolean;
};

export function TextareaField({
  id,
  label,
  description,
  optional,
  ...props
}: TextareaFieldProps) {
  return (
    <Field>
      <FieldLabel htmlFor={id}>
        {label}
        {optional && (
          <span className="font-normal text-muted-foreground">(optional)</span>
        )}
      </FieldLabel>
      <Textarea id={id} {...props} />
      {description && <FieldDescription>{description}</FieldDescription>}
    </Field>
  );
}

export type SelectOption = { value: string; label: string };

const UNSET_VALUE = "__unset";

type SelectFieldProps = {
  id: string;
  label: React.ReactNode;
  options: readonly SelectOption[];
  value: string;
  onValueChange: (value: string) => void;
  placeholder?: string;
  /** Value emitted when the "unset" sentinel entry is chosen. */
  emptyValue?: string;
  unsetLabel?: string;
  disabled?: boolean;
  className?: string;
  triggerClassName?: string;
};

export function SelectField({
  id,
  label,
  options,
  value,
  onValueChange,
  placeholder,
  emptyValue = UNSET_VALUE,
  unsetLabel,
  disabled,
  className,
  triggerClassName,
}: SelectFieldProps) {
  const showUnset = unsetLabel !== undefined;
  const selected = value === "" || value === emptyValue;

  return (
    <Field className={className}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Select
        value={selected ? UNSET_VALUE : value}
        disabled={disabled}
        onValueChange={(next) =>
          onValueChange(next === UNSET_VALUE ? emptyValue : next)
        }
      >
        <SelectTrigger id={id} className={cn("w-full", triggerClassName)}>
          <SelectValue placeholder={placeholder} />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {showUnset && (
              <SelectItem value={UNSET_VALUE}>{unsetLabel}</SelectItem>
            )}
            {options.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectGroup>
        </SelectContent>
      </Select>
    </Field>
  );
}
