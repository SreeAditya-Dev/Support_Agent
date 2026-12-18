"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckIcon,
  ChevronDownIcon,
  PencilIcon,
  SearchIcon,
} from "lucide-react";

import {
  ApiError,
  getModelCatalog,
  listModels,
  type ModelOption,
  type ModelPurpose,
} from "@/lib/api";
import { cn } from "@/lib/utils";

import { ErrorAlert } from "@/components/error-alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";

type ModelGroup = { label: string; items: ModelOption[] };

function groupModels(models: ModelOption[]): ModelGroup[] {
  const chat: ModelOption[] = [];
  const embedding: ModelOption[] = [];
  const other: ModelOption[] = [];
  for (const model of models) {
    const isChat =
      model.purposes.includes("decision") ||
      model.purposes.includes("generation");
    const isEmbedding = model.purposes.includes("embedding");
    if (isEmbedding && !isChat) {
      embedding.push(model);
    } else if (isChat) {
      chat.push(model);
    } else {
      other.push(model);
    }
  }
  const byId = (a: ModelOption, b: ModelOption) => a.id.localeCompare(b.id);
  return [
    { label: "Likely chat", items: chat.sort(byId) },
    { label: "Likely embedding", items: embedding.sort(byId) },
    { label: "Other", items: other.sort(byId) },
  ].filter((group) => group.items.length > 0);
}

/**
 * Searchable model combobox (plan §10.2). Discovery runs server-side through
 * `listModels`; the curated catalog is shown with a badge when discovery fails.
 * Manual model ids are always available for deployments the provider omits.
 */
export function ModelPicker({
  credentialId,
  purpose,
  value,
  onSelect,
  disabled,
}: {
  credentialId: string | null;
  purpose: ModelPurpose;
  value: string;
  onSelect: (model: ModelOption) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [models, setModels] = useState<ModelOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [manualMode, setManualMode] = useState(false);
  const [manualId, setManualId] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setError(null);
    const request = credentialId
      ? listModels(credentialId, purpose, debouncedQuery || undefined)
      : getModelCatalog(purpose, debouncedQuery || undefined);
    request
      .then((rows) => {
        if (!active) return;
        setModels(rows);
        setLoading(false);
      })
      .catch((cause) => {
        if (!active) return;
        setError(
          cause instanceof ApiError
            ? cause.message
            : "Could not load models. Try again.",
        );
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, credentialId, purpose, debouncedQuery, reloadToken]);

  function handleOpenChange(next: boolean) {
    setOpen(next);
    if (next) {
      setQuery("");
      setDebouncedQuery("");
      setManualMode(false);
      setManualId("");
    }
  }

  const groups = useMemo(() => groupModels(models), [models]);
  const usingCatalog =
    models.length > 0 && models.every((model) => model.source === "catalog");

  function selectModel(model: ModelOption) {
    onSelect(model);
    setOpen(false);
  }

  function submitManual(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = manualId.trim();
    if (!id) return;
    selectModel({
      id,
      label: id,
      purposes: [purpose],
      source: "manual",
      context_window: null,
      dimensions: null,
    });
  }

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          role="combobox"
          aria-expanded={open}
          aria-label="Select a model"
          disabled={disabled}
          className="h-11 w-full justify-between px-3 font-normal"
        >
          <span
            className={cn(
              "truncate font-mono text-xs",
              !value && "font-sans text-sm text-muted-foreground",
            )}
          >
            {value || "Select a model"}
          </span>
          <ChevronDownIcon aria-hidden="true" className="opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-[min(32rem,calc(100vw-3rem))] p-0"
      >
        <div className="flex flex-col">
          <div className="flex items-center gap-2 border-b px-3">
            <SearchIcon
              aria-hidden="true"
              className="size-4 shrink-0 text-muted-foreground"
            />
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search models"
              aria-label="Search models"
              autoFocus
              className="h-11 border-0 bg-transparent px-0 shadow-none focus-visible:ring-0 dark:bg-transparent"
            />
            {loading && <Spinner className="size-4 shrink-0" />}
          </div>

          {usingCatalog && !loading && (
            <p className="border-b px-3 py-2 text-xs text-muted-foreground">
              Live discovery is unavailable. Showing the curated catalog.
            </p>
          )}

          <ScrollArea className="max-h-72">
            {error && (
              <div className="p-3">
                <ErrorAlert
                  description={error}
                  onRetry={() => setReloadToken((token) => token + 1)}
                />
              </div>
            )}

            {!error && loading && models.length === 0 && (
              <div className="flex flex-col gap-2 p-3" aria-busy="true">
                <span role="status" className="sr-only">
                  Loading models
                </span>
                {Array.from({ length: 4 }, (_, index) => (
                  <Skeleton key={index} className="h-10 w-full" />
                ))}
              </div>
            )}

            {!error && !loading && models.length === 0 && (
              <p className="px-3 py-6 text-center text-sm text-muted-foreground">
                No models match this search.
              </p>
            )}

            {!error &&
              groups.map((group) => (
                <div key={group.label} className="py-1">
                  <p className="px-3 py-1 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                    {group.label}
                  </p>
                  {group.items.map((model) => {
                    const selected = value === model.id;
                    return (
                      <button
                        key={`${group.label}-${model.id}`}
                        type="button"
                        onClick={() => selectModel(model)}
                        className={cn(
                          "flex min-h-11 w-full items-center justify-between gap-3 px-3 py-2 text-left transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none",
                          selected && "bg-accent/60",
                        )}
                      >
                        <span className="flex min-w-0 flex-col gap-0.5">
                          <span className="truncate font-mono text-xs">
                            {model.id}
                          </span>
                          {model.label !== model.id && (
                            <span className="truncate text-xs text-muted-foreground">
                              {model.label}
                            </span>
                          )}
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5">
                          {model.source === "catalog" && (
                            <Badge variant="secondary">catalog</Badge>
                          )}
                          {selected && (
                            <CheckIcon
                              aria-hidden="true"
                              className="size-4 text-primary"
                            />
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              ))}
          </ScrollArea>

          <div className="border-t p-2">
            {manualMode ? (
              <form
                onSubmit={submitManual}
                className="flex flex-col gap-2 p-1"
              >
                <label
                  htmlFor="manual-model-id"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Model id
                </label>
                <div className="flex items-center gap-2">
                  <Input
                    id="manual-model-id"
                    value={manualId}
                    onChange={(event) => setManualId(event.target.value)}
                    placeholder="provider/model-id"
                    autoFocus
                    className="h-11 font-mono text-xs"
                  />
                  <Button
                    type="submit"
                    className="h-11"
                    disabled={!manualId.trim()}
                  >
                    Use model
                  </Button>
                </div>
              </form>
            ) : (
              <Button
                type="button"
                variant="ghost"
                className="h-11 w-full justify-start"
                onClick={() => setManualMode(true)}
              >
                <PencilIcon data-icon="inline-start" />
                Enter model id manually
              </Button>
            )}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}
