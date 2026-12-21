"use client";

import { useState } from "react";
import { WorkflowIcon } from "lucide-react";
import { toast } from "sonner";

import { ApiError, setAutoTriage } from "@/lib/api";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

/** Owner switch for the ticket pipeline (backend: `app/services/auto_triage.py`). */
export function AutoTriageCard({ initial }: { initial: boolean }) {
  const [enabled, setEnabled] = useState(initial);
  const [saving, setSaving] = useState(false);

  async function change(next: boolean) {
    setSaving(true);
    try {
      await setAutoTriage(next);
      setEnabled(next);
      toast.success(next ? "Auto-triage is on" : "Auto-triage is off");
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
          Decide what happens to a ticket the moment it is created.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-center gap-3">
          <Switch
            id="auto-triage"
            checked={enabled}
            disabled={saving}
            onCheckedChange={(next) => void change(next)}
          />
          <Label htmlFor="auto-triage" className="text-sm font-medium">
            {enabled ? "On" : "Off"}
          </Label>
        </div>
        <dl className="grid gap-3 text-sm md:grid-cols-2">
          <div className="flex flex-col gap-1">
            <dt className="font-medium">On</dt>
            <dd className="text-muted-foreground">
              The Decision model picks the team and its department. The
              knowledge base then drafts an answer for the agent, or the
              ticket is escalated to a human when nothing supports one.
            </dd>
          </div>
          <div className="flex flex-col gap-1">
            <dt className="font-medium">Off</dt>
            <dd className="text-muted-foreground">
              Nothing runs on create. Tickets wait unassigned and agents pick
              them up directly, still able to route, draft and escalate by
              hand.
            </dd>
          </div>
        </dl>
      </CardContent>
    </Card>
  );
}
