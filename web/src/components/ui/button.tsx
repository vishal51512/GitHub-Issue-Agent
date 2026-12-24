import { Slot } from "@radix-ui/react-slot";
import { cva } from "class-variance-authority";
import type { ComponentProps } from "react";
const styles = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-lg px-4 py-2 font-medium transition disabled:opacity-50 focus-visible:ring-2",
  {
    variants: {
      variant: {
        default: "bg-indigo-600 text-white hover:bg-indigo-700",
        outline: "bg-white border border-slate-200 hover:bg-slate-50",
        danger: "bg-red-50 text-red-700",
      },
    },
    defaultVariants: { variant: "default" },
  },
);
export function Button({
  asChild,
  variant,
  ...props
}: ComponentProps<"button"> & {
  asChild?: boolean;
  variant?: "outline" | "danger" | "default";
}) {
  const Comp = asChild ? Slot : "button";
  return <Comp className={styles({ variant })} {...props} />;
}
