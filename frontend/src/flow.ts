/**
 * The mission, as one state machine. Every screen reads from this and calls one verb;
 * nothing else in the app talks to the network.
 */

import { useCallback, useRef, useState } from "react";
import { ApiError, api, patch, passportUserId, post, put, remove } from "./api";
import type {
  Answer,
  ChoicePayload,
  Evidence,
  Handoff,
  Mission,
  Overview,
  Passport,
  Results,
} from "./types";

export type Stage = "composer" | "questions" | "overview" | "results" | "choice" | "passport";

export const STEPS: ReadonlyArray<readonly [Stage, string]> = [
  ["composer", "Request"],
  ["questions", "Questions"],
  ["overview", "Market"],
  ["results", "Options"],
  ["choice", "Choice"],
];

export interface Drawer {
  open: boolean;
  loading: boolean;
  data: Evidence | null;
  error: string | null;
}

export interface Notice {
  message: string;
  hint: string;
}

export interface Flow {
  stage: Stage;
  mission: Mission | null;
  overview: Overview | null;
  results: Results | null;
  choice: ChoicePayload | null;
  handoff: Handoff | null;
  passport: Passport | null;
  drawer: Drawer;
  busy: string | null;
  error: Notice | null;
  announcement: { text: string; nonce: number };
  go: (stage: Stage) => void;
  reached: (stage: Stage) => boolean;
  announce: (text: string) => void;
  start: (text: string) => Promise<void>;
  answer: (answers: Answer[]) => Promise<void>;
  refine: (changes: { field: string; value: string }[]) => Promise<void>;
  order: (type: string, params?: Record<string, string>) => Promise<void>;
  choose: () => Promise<void>;
  goToShop: (recordId: string) => Promise<void>;
  evidence: (recordId: string) => Promise<Evidence>;
  evidenceFor: (recordId: string) => Promise<void>;
  closeDrawer: () => void;
  loadPassport: () => Promise<void>;
  saveFact: (fact: { type: string; value: string; unit: string; consent: boolean }) => Promise<void>;
  revokePassport: () => Promise<void>;
  exportPassport: () => Promise<Passport>;
  downloadPassport: () => Promise<void>;
  erasePassport: () => Promise<void>;
}

const EMPTY_ANNOUNCEMENT = { text: "", nonce: 0 };

export function useFlow(): Flow {
  const [stage, setStage] = useState<Stage>("composer");
  const [mission, setMission] = useState<Mission | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [results, setResults] = useState<Results | null>(null);
  const [choice, setChoice] = useState<ChoicePayload | null>(null);
  const [handoff, setHandoff] = useState<Handoff | null>(null);
  const [passport, setPassport] = useState<Passport | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<Notice | null>(null);
  const [announcement, setAnnouncement] = useState(EMPTY_ANNOUNCEMENT);
  const [drawer, setDrawer] = useState<Drawer>({ open: false, loading: false, data: null, error: null });
  const passportLoading = useRef(false);

  const announce = useCallback((text: string) => {
    setAnnouncement((previous) => ({ text, nonce: previous.nonce + 1 }));
  }, []);

  const fail = useCallback((cause: unknown) => {
    const notice =
      cause instanceof ApiError
        ? { message: cause.message, hint: cause.hint }
        : { message: (cause as Error)?.message || "Something went wrong.", hint: "" };
    setError(notice);
  }, []);

  const reached = useCallback(
    (target: Stage): boolean => {
      if (!mission) return target === "composer";
      if (target === "composer" || target === "questions") return true;
      if (target === "overview") return Boolean(overview);
      if (target === "results") return Boolean(results);
      if (target === "choice") return Boolean(choice);
      return true;
    },
    [mission, overview, results, choice],
  );

  const go = useCallback(
    (target: Stage) => {
      if (target !== "passport" && !reached(target)) return;
      setStage(target);
      setError(null);
    },
    [reached],
  );

  const readMarket = useCallback(async (id: string) => {
    const fresh = await post<Overview>(`/api/v1/missions/${id}/research`);
    const options = await api<Results>(`/api/v1/missions/${id}/results?top=10`);
    setOverview(fresh);
    setResults(options);
    setStage("overview");
    announce(
      `${fresh.variants} distinct options found across ${fresh.sources} ${fresh.sources === 1 ? "shop" : "shops"}.`,
    );
  }, [announce]);

  const start = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (trimmed.length < 8) {
        setError({
          message: "Tell the agent a little more — what the item is and what matters about it.",
          hint: "",
        });
        return;
      }
      setBusy("start");
      setError(null);
      announce("Reading your request.");
      try {
        const created = await post<Mission>("/api/v1/missions", { text: trimmed });
        setMission(created);
        setOverview(null);
        setResults(null);
        setChoice(null);
        setHandoff(null);
        if (created.questions && created.questions.length) {
          setStage("questions");
          announce(`${created.questions.length} question(s) can change the answer.`);
        } else {
          await readMarket(created.mission_id);
        }
      } catch (cause) {
        fail(cause);
      } finally {
        setBusy(null);
      }
    },
    [announce, fail, readMarket],
  );

  const answer = useCallback(
    async (answers: Answer[]) => {
      if (!mission) return;
      setBusy("answers");
      setError(null);
      announce("Recording your answers.");
      try {
        const updated = await post<Mission>(`/api/v1/missions/${mission.mission_id}/answers`, { answers });
        setMission(updated);
        await readMarket(updated.mission_id);
      } catch (cause) {
        fail(cause);
      } finally {
        setBusy(null);
      }
    },
    [announce, fail, mission, readMarket],
  );

  const refine = useCallback(
    async (changes: { field: string; value: string }[]) => {
      if (!mission) return;
      if (!changes.length) {
        setError({ message: "Fill in the one requirement you want to change.", hint: "" });
        return;
      }
      setBusy("refine");
      setError(null);
      announce("Applying your change and re-reading the shops from that rule forward.");
      try {
        const payload = await patch<{ mission: Mission; requirement_version: number; rerun?: { research_rerun?: boolean } }>(
          `/api/v1/missions/${mission.mission_id}/requirements`,
          { changes },
        );
        setMission(payload.mission);
        setChoice(null);
        setHandoff(null);
        const fresh = await api<Overview>(`/api/v1/missions/${payload.mission.mission_id}/overview`);
        const options = await api<Results>(`/api/v1/missions/${payload.mission.mission_id}/results?top=10`);
        setOverview(fresh);
        setResults(options);
        setStage("overview");
        announce(
          `Requirement version ${payload.requirement_version} recorded. ${
            payload.rerun?.research_rerun
              ? "The shops were read again."
              : "The same listings were scored against the new rule."
          }`,
        );
      } catch (cause) {
        fail(cause);
      } finally {
        setBusy(null);
      }
    },
    [announce, fail, mission],
  );

  const order = useCallback(
    async (type: string, params: Record<string, string> = {}) => {
      if (!mission) return;
      setBusy(`order:${type}`);
      setError(null);
      announce("Re-ordering the options the way you asked.");
      try {
        const payload = await post<Results>(`/api/v1/missions/${mission.mission_id}/actions`, { type, params });
        setResults(payload);
        if (payload.action?.note) announce(payload.action.note);
      } catch (cause) {
        fail(cause);
      } finally {
        setBusy(null);
      }
    },
    [announce, fail, mission],
  );

  const choose = useCallback(async () => {
    if (!mission) return;
    setBusy("choose");
    setError(null);
    announce("Choosing, and naming what the choice costs.");
    try {
      const payload = await post<ChoicePayload>(`/api/v1/missions/${mission.mission_id}/actions`, { type: "choose" });
      setChoice(payload);
      setStage("choice");
    } catch (cause) {
      fail(cause);
    } finally {
      setBusy(null);
    }
  }, [announce, fail, mission]);

  const goToShop = useCallback(
    async (recordId: string) => {
      if (!mission) return;
      setBusy("handoff");
      setError(null);
      announce("Checking the price and stock before you leave.");
      try {
        const payload = await post<{ handoff: Handoff }>(`/api/v1/missions/${mission.mission_id}/handoff`, {
          record_id: recordId,
        });
        setHandoff(payload.handoff);
        setStage("choice");
      } catch (cause) {
        fail(cause);
      } finally {
        setBusy(null);
      }
    },
    [announce, fail, mission],
  );

  const evidence = useCallback(
    (recordId: string) => {
      if (!mission) return Promise.reject(new ApiError("Start a request first."));
      return api<Evidence>(`/api/v1/offers/${recordId}/evidence?mission_id=${mission.mission_id}`);
    },
    [mission],
  );

  const evidenceFor = useCallback(
    async (recordId: string) => {
      setDrawer({ open: true, loading: true, data: null, error: null });
      try {
        const data = await evidence(recordId);
        setDrawer({ open: true, loading: false, data, error: null });
      } catch (cause) {
        const message = cause instanceof ApiError ? cause.message : (cause as Error)?.message || "The record could not be read.";
        setDrawer({ open: true, loading: false, data: null, error: message });
      }
    },
    [evidence],
  );

  const closeDrawer = useCallback(() => setDrawer((current) => ({ ...current, open: false })), []);

  const loadPassport = useCallback(async () => {
    if (passportLoading.current) return;
    passportLoading.current = true;
    try {
      setPassport(await api<Passport>(`/api/v1/passport?user_id=${encodeURIComponent(passportUserId())}`));
    } catch (cause) {
      fail(cause);
    } finally {
      passportLoading.current = false;
    }
  }, [fail]);

  const saveFact = useCallback(
    async (fact: { type: string; value: string; unit: string; consent: boolean }) => {
      const value = fact.value.trim();
      if (!value) {
        setError({ message: "Write the fact you want to save.", hint: "" });
        return;
      }
      if (!fact.consent) {
        setError({ message: "Nothing is stored without your permission.", hint: "" });
        return;
      }
      setBusy("passport");
      setError(null);
      announce("Saving your fact.");
      try {
        setPassport(
          await put<Passport>("/api/v1/passport", {
            user_id: passportUserId(),
            grant_scopes: ["shopping"],
            facts: [
              {
                type: fact.type,
                value,
                unit: fact.unit.trim() || null,
                consent_scope: "shopping",
                source: "user",
              },
            ],
          }),
        );
        announce("Saved. Only a search you start may use it.");
      } catch (cause) {
        fail(cause);
      } finally {
        setBusy(null);
      }
    },
    [announce, fail],
  );

  const revokePassport = useCallback(async () => {
    setBusy("passport");
    setError(null);
    announce("Withdrawing permission to use your passport.");
    try {
      setPassport(
        await put<Passport>("/api/v1/passport", {
          user_id: passportUserId(),
          revoke_scopes: ["shopping"],
          facts: [],
        }),
      );
      announce("Permission withdrawn. Your facts are kept, and no search may use them.");
    } catch (cause) {
      fail(cause);
    } finally {
      setBusy(null);
    }
  }, [announce, fail]);

  const exportPassport = useCallback(async () => {
    setError(null);
    try {
      return await api<Passport>(`/api/v1/passport/export?user_id=${encodeURIComponent(passportUserId())}`);
    } catch (cause) {
      fail(cause);
      throw cause;
    }
  }, [fail]);

  /** The export is a file the reader keeps: fetch it, hand it to the browser, say so. */
  const downloadPassport = useCallback(async () => {
    announce("Exporting everything in your passport.");
    try {
      const payload = await exportPassport();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "shopping-passport.json";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      announce("Your passport was written to a file in your downloads.");
    } catch {
      /* fail() already put the reason on screen; nothing is claimed here. */
    }
  }, [announce, exportPassport]);

  const erasePassport = useCallback(async () => {
    setBusy("passport");
    setError(null);
    announce("Deleting your passport.");
    try {
      const receipt = await remove<{ facts_deleted: number; derived_copies_deleted: number }>(
        `/api/v1/passport?user_id=${encodeURIComponent(passportUserId())}`,
      );
      setPassport(await api<Passport>(`/api/v1/passport?user_id=${encodeURIComponent(passportUserId())}`));
      announce(`Deleted ${receipt.facts_deleted} fact(s) and ${receipt.derived_copies_deleted} copy/copies of them.`);
    } catch (cause) {
      fail(cause);
    } finally {
      setBusy(null);
    }
  }, [announce, fail]);

  return {
    stage,
    mission,
    overview,
    results,
    choice,
    handoff,
    passport,
    drawer,
    busy,
    error,
    announcement,
    go,
    reached,
    announce,
    start,
    answer,
    refine,
    order,
    choose,
    goToShop,
    evidence,
    evidenceFor,
    closeDrawer,
    loadPassport,
    saveFact,
    revokePassport,
    exportPassport,
    downloadPassport,
    erasePassport,
  };
}
