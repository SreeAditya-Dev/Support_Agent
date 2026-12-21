"use client";

import { useState } from "react";
import { WorkflowIcon } from "lucide-react";
import { toast } from "sonner";

import { ApiError, setAutoTriage, type AutoTriageFlags } from "@/lib/api";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

const SWITCHES: {
  key: keyof AutoTriageFlags;
  id: string;
  label: string;
  on: string;
  off: string;
}[] = [
  {
    key: "routing",
    id: "auto-routing",
    label: "Routing",
    on: "On create, the Decision model picks the team and its department.",
    off: "Agents pick the team by hand (Assign to me, then set the team).",
  },
  {
    key: "draft",
    id: "auto-draft",
    label: "Draft reply",
    on: "On create, the knowledge base writes a draft for the agent. Nothing is sent to the customer.",
    off: "Agents write replies themselves, or click Draft a reply when they want one.",
  },
];

/** Owner switches for new tickets (backend: `app/services/auto_triage.py`). */
export function AutoTriageCard({ initial }: { initial: AutoTriageFlags }) {
  const [flags, setFlags] = useState(initial);
  const [saving, setSaving] = useState(false);

  async function change(key: keyof AutoTriageFlags, next: boolean) {
    const updated = { ...flags, [key]: next };
    setSaving(true);
    try {
      setFlags(await setAutoTriage(updated));
      toast.success(`${key === "routing" ? "Routing" : "Draft reply"} ${next ? "on" : "off"}`);
    } catch (cause) {
      toast.error(
        cause instanceof ApiError
          ? cause.message
          : "Could not change auto-triage. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <WorkflowIcon
            aria-hidden="true"
            className="size-4 text-muted-foreground"
          />
          Auto-triage
        </CardTitle>
        <CardDescription>
          Choose what the system does to a new ticket. Each step is separate.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {SWITCHES.map((item) => (
          <div key={item.key} className="flex flex-col gap-2">
            <div className="flex items-center gap-3">
              <Switch
                id={item.id}
                checked={flags[item.key]}
                disabled={saving}
                onCheckedChange={(next) => void change(item.key, next)}
              />
              <Label htmlFor={item.id} className="text-sm font-medium">
                {item.label}: {flags[item.key] ? "On" : "Off"}
              </Label>
            </div>
            <p className="text-sm text-muted-foreground">
              {flags[item.key] ? item.on : item.off}
            </p>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
