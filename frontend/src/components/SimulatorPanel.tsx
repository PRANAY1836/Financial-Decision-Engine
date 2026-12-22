import { useCallback, useEffect, useState } from 'react';

import {
  ApiError,
  archiveScenario,
  createScenario,
  EMI_MODES,
  evaluatePurchase,
  evaluateScenario,
  listScenarios,
  TARGET_DATE_OUT_OF_RANGE,
  type EmiMode,
  type IncomeCertainty,
  type PurchaseScenario,
  type SimulationResponse,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import {
  buildScenarioCreate,
  buildSimulationRequest,
  emptySimulatorForm,
  formFromScenario,
  type SimulatorFieldErrors,
  type SimulatorFormValues,
} from '../lib/simulatorForm.ts';
import { EMI_MODE_LABELS, toggleClass } from '../lib/simulatorView.ts';
import { browserTimezone, localDate } from '../lib/snapshotForm.ts';
import { formatDay } from '../lib/stsView.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';
import { SimulatorIcon } from './icons.tsx';
import { SimulationResults } from './SimulatorResults.tsx';
import { EmptyState } from './ui.tsx';

interface Shown {
  simulation: SimulationResponse;
  title: string | null;
  /** Bumped on every evaluation so the results start from the Cash now chart again. */
  key: number;
}

const CERTAINTY_OPTIONS: { value: IncomeCertainty; label: string }[] = [
  { value: 'CONFIRMED_ONLY', label: 'Confirmed only' },
  { value: 'INCLUDE_ESTIMATED', label: 'Include estimated' },
];

const CERTAINTY_LABELS: Record<IncomeCertainty, string> = {
  CONFIRMED_ONLY: 'confirmed income only',
  INCLUDE_ESTIMATED: 'includes estimated income',
};

type TextField = {
  [K in keyof SimulatorFormValues]: SimulatorFormValues[K] extends string ? K : never;
}[keyof SimulatorFormValues];

const QUICK_AMOUNTS = [
  { label: '₹1,000', value: '1000' },
  { label: '₹5,000', value: '5000' },
  { label: '₹15,000', value: '15000' },
  { label: '₹50,000', value: '50000' },
] as const;

function ScenarioForm({
  values,
  errors,
  busy,
  onChange,
  onEvaluate,
  onSave,
}: {
  values: SimulatorFormValues;
  errors: SimulatorFieldErrors;
  busy: boolean;
  onChange: (values: SimulatorFormValues) => void;
  onEvaluate: () => void;
  onSave: () => void;
}) {
  const text = (field: TextField) => ({
    value: values[field],
    onChange: (event: { target: { value: string } }) => {
      onChange({ ...values, [field]: event.target.value });
    },
  });
  return (
    <form
      aria-label="Purchase to simulate"
      className="space-y-4 rounded-xl border border-line bg-card shadow-xs p-5"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        onEvaluate();
      }}
    >
      <div role="group" aria-label="Quick amounts" className="flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-xs text-slate-500">Quick amounts</span>
        {QUICK_AMOUNTS.map((preset) => (
          <button
            key={preset.value}
            type="button"
            aria-label={`Set price to ${preset.label}`}
            aria-pressed={values.purchaseAmountInr === preset.value}
            className={`rounded-full px-3 py-1 text-xs font-medium tabular-nums ring-1 ring-inset transition-colors duration-150 ${
              values.purchaseAmountInr === preset.value
                ? 'bg-emerald-500 text-on-accent ring-emerald-500'
                : 'bg-inset text-slate-700 ring-line hover:bg-hover'
            }`}
            onClick={() => {
              onChange({ ...values, purchaseAmountInr: preset.value });
            }}
          >
            {preset.label}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Field label="What are you buying?" error={errors.title} hint="Needed only to save it.">
          <input className={inputClass} name="title" placeholder="Laptop" {...text('title')} />
        </Field>
        <div>
          <Field label="Price (₹)" error={errors.purchaseAmountInr}>
            <input
              className={inputClass}
              name="purchase_amount_inr"
              inputMode="decimal"
              placeholder="60000"
              {...text('purchaseAmountInr')}
            />
          </Field>
        </div>
        <Field
          label="Purchase date"
          error={errors.targetDate}
          hint="From today to the end of the horizon."
        >
          <input
            type="date"
            className={inputClass}
            name="target_date"
            min="2000-01-01"
            max="2999-12-31"
            {...text('targetDate')}
          />
        </Field>
        <Field
          label="Horizon (days)"
          error={errors.horizonDays}
          hint="1 to 365. Leave blank to use your profile default."
        >
          <input
            className={inputClass}
            name="horizon_days"
            inputMode="numeric"
            placeholder="Your default"
            {...text('horizonDays')}
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Income certainty" className="flex gap-1">
          {CERTAINTY_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={toggleClass(values.incomeCertainty === option.value)}
              aria-pressed={values.incomeCertainty === option.value}
              onClick={() => {
                onChange({ ...values, incomeCertainty: option.value });
              }}
            >
              {option.label}
            </button>
          ))}
        </div>
        {values.incomeCertainty === 'INCLUDE_ESTIMATED' ? (
          <span
            className="inline-flex items-center rounded-full bg-amber-500/20 px-2 py-0.5 text-xs font-medium text-amber-200 ring-1 ring-amber-500/30 ring-inset"
            data-testid="estimated-income-caution"
          >
            ⚠ Counts estimated income — it may not arrive
          </span>
        ) : null}
      </div>
      <label className="flex items-center gap-2 text-sm font-medium text-slate-700">
        <input
          type="checkbox"
          name="with_emi"
          checked={values.withEmi}
          onChange={(event) => {
            onChange({ ...values, withEmi: event.target.checked });
          }}
        />
        Compare with an EMI
      </label>
      {values.withEmi ? (
        <fieldset className="grid grid-cols-1 gap-4 rounded-xl border border-line bg-card shadow-xs p-4 sm:grid-cols-2">
          <legend className="px-1 text-sm font-medium text-slate-700">EMI terms</legend>
          <Field label="EMI type">
            <select
              className={inputClass}
              name="emi_mode"
              value={values.emiMode}
              onChange={(event) => {
                onChange({ ...values, emiMode: event.target.value as EmiMode });
              }}
            >
              {EMI_MODES.map((mode) => (
                <option key={mode} value={mode}>
                  {EMI_MODE_LABELS[mode]}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Tenure (months)" error={errors.tenureMonths} hint="1 to 120 months.">
            <input
              className={inputClass}
              name="tenure_months"
              inputMode="numeric"
              placeholder="12"
              {...text('tenureMonths')}
            />
          </Field>
          <Field
            label="Interest rate (% a year)"
            error={errors.annualInterestRatePct}
            hint={
              values.emiMode === 'NO_COST_EMI'
                ? "The lender's rate: the seller's discount pays the interest."
                : 'Such as 15 or 10.5.'
            }
          >
            <input
              className={inputClass}
              name="annual_interest_rate_pct"
              inputMode="decimal"
              placeholder="15"
              {...text('annualInterestRatePct')}
            />
          </Field>
          <Field label="Down payment (₹, optional)" error={errors.downPaymentInr}>
            <input
              className={inputClass}
              name="down_payment_inr"
              inputMode="decimal"
              placeholder="0"
              {...text('downPaymentInr')}
            />
          </Field>
          <Field label="Processing fee (₹, optional)" error={errors.processingFeeInr}>
            <input
              className={inputClass}
              name="processing_fee_inr"
              inputMode="decimal"
              placeholder="0"
              {...text('processingFeeInr')}
            />
          </Field>
          <label className="flex items-center gap-2 self-end pb-2 text-sm font-medium text-slate-700">
            <input
              type="checkbox"
              name="apply_gst_on_interest"
              checked={values.applyGstOnInterest}
              onChange={(event) => {
                onChange({ ...values, applyGstOnInterest: event.target.checked });
              }}
            />
            Add 18% GST on interest
          </label>
        </fieldset>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={primaryButton} disabled={busy}>
          {busy ? 'Working…' : 'Simulate'}
        </button>
        <button type="button" className={secondaryButton} disabled={busy} onClick={onSave}>
          Save scenario
        </button>
      </div>
    </form>
  );
}

function ScenarioSummary({ scenario }: { scenario: PurchaseScenario }) {
  const emi = scenario.emi;
  const plan = emi
    ? `EMI: ${EMI_MODE_LABELS[emi.mode]}, ${String(emi.tenure_months)} months at ` +
      `${emi.annual_interest_rate_pct}%`
    : 'cash only';
  return (
    <p className="text-xs text-slate-600">
      {formatINR(scenario.purchase_amount_inr)} on {formatDay(scenario.target_date)} ·{' '}
      {String(scenario.horizon_days)}-day horizon · {CERTAINTY_LABELS[scenario.income_certainty]}
      {` · ${plan}`}
    </p>
  );
}

function SavedScenarios({
  scenarios,
  includeArchived,
  busyId,
  error,
  onIncludeArchived,
  onEvaluate,
  onLoad,
  onArchive,
}: {
  scenarios: PurchaseScenario[] | null;
  includeArchived: boolean;
  busyId: string | null;
  error: DescribedError | null;
  onIncludeArchived: (value: boolean) => void;
  onEvaluate: (scenario: PurchaseScenario) => void;
  onLoad: (scenario: PurchaseScenario) => void;
  onArchive: (scenario: PurchaseScenario) => void;
}) {
  return (
    <section aria-labelledby="saved-scenarios-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="saved-scenarios-heading" className="font-medium text-slate-900">
          Saved scenarios
        </h3>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={includeArchived}
            onChange={(event) => {
              onIncludeArchived(event.target.checked);
            }}
          />
          Show archived
        </label>
      </div>
      <InlineError error={error} />
      {scenarios === null ? <p className="text-sm text-slate-600">Loading scenarios…</p> : null}
      {scenarios?.length === 0 ? (
        <p className="text-sm text-slate-600">No saved scenarios yet.</p>
      ) : null}
      {scenarios && scenarios.length > 0 ? (
        <ul className="divide-y divide-slate-100 rounded-xl border border-line bg-card shadow-xs">
          {scenarios.map((scenario) => (
            <li
              key={scenario.id}
              aria-labelledby={`scenario-${scenario.id}`}
              className="flex flex-wrap items-start justify-between gap-3 p-3"
            >
              <div className="min-w-0 grow basis-64">
                <p id={`scenario-${scenario.id}`} className="text-sm font-medium text-slate-900">
                  {scenario.title}
                </p>
                <ScenarioSummary scenario={scenario} />
                {scenario.notes ? (
                  <p className="mt-1 text-xs text-slate-500">{scenario.notes}</p>
                ) : null}
                {scenario.is_archived ? (
                  <span className="mt-1 inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 ring-1 ring-slate-300 ring-inset">
                    Archived
                  </span>
                ) : null}
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className={secondaryButton}
                  disabled={busyId !== null}
                  onClick={() => {
                    onEvaluate(scenario);
                  }}
                >
                  {busyId === scenario.id ? 'Simulating…' : 'Re-evaluate'}
                </button>
                <button
                  type="button"
                  className={secondaryButton}
                  disabled={busyId !== null}
                  onClick={() => {
                    onLoad(scenario);
                  }}
                >
                  Load into form
                </button>
                {scenario.is_archived ? null : (
                  <button
                    type="button"
                    className={secondaryButton}
                    disabled={busyId !== null}
                    onClick={() => {
                      onArchive(scenario);
                    }}
                  >
                    Archive
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

export function SimulatorPanel({ accessToken }: { accessToken: string }) {
  const [today] = useState(() => localDate(browserTimezone()));
  const [values, setValues] = useState<SimulatorFormValues>(() => emptySimulatorForm(today));
  const [errors, setErrors] = useState<SimulatorFieldErrors>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DescribedError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [shown, setShown] = useState<Shown | null>(null);
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [scenarios, setScenarios] = useState<PurchaseScenario[] | null>(null);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [listError, setListError] = useState<DescribedError | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listScenarios(accessToken, { includeArchived, signal: controller.signal })
      .then((list) => {
        setScenarios(list);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setListError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, includeArchived, reloadKey, handleSessionProblem]);

  const show = (simulation: SimulationResponse, title: string | null) => {
    setShown((current) => ({ simulation, title, key: (current?.key ?? 0) + 1 }));
  };

  const fail = (caught: unknown) => {
    if (handleSessionProblem(caught)) {
      return;
    }
    if (caught instanceof ApiError && caught.code === TARGET_DATE_OUT_OF_RANGE) {
      setErrors({ targetDate: caught.message });
      return;
    }
    setError(describeApiError(caught));
  };

  const evaluate = async () => {
    setNotice(null);
    setError(null);
    const built = buildSimulationRequest(values);
    if (!built.ok) {
      setErrors(built.errors);
      return;
    }
    setErrors({});
    setBusy(true);
    try {
      show(await evaluatePurchase(accessToken, built.body), values.title.trim() || null);
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setNotice(null);
    setError(null);
    const built = buildScenarioCreate(values);
    if (!built.ok) {
      setErrors(built.errors);
      return;
    }
    setErrors({});
    setBusy(true);
    try {
      const saved = await createScenario(accessToken, built.body);
      setNotice(`Saved “${saved.title}”.`);
      setReloadKey((key) => key + 1);
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  };

  const evaluateSaved = async (scenario: PurchaseScenario) => {
    setListError(null);
    setBusyId(scenario.id);
    try {
      show(await evaluateScenario(accessToken, scenario.id), scenario.title);
    } catch (caught) {
      if (!handleSessionProblem(caught)) {
        setListError(describeApiError(caught));
      }
    } finally {
      setBusyId(null);
    }
  };

  const archive = async (scenario: PurchaseScenario) => {
    setListError(null);
    setBusyId(scenario.id);
    try {
      await archiveScenario(accessToken, scenario.id);
      setReloadKey((key) => key + 1);
    } catch (caught) {
      if (!handleSessionProblem(caught)) {
        setListError(describeApiError(caught));
      }
    } finally {
      setBusyId(null);
    }
  };

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Purchase Impact Simulator</h2>
        <p className="mt-1 text-sm text-slate-600">
          See what a purchase does to your cash before you make it: pay now, wait for a safe date,
          or pay in EMIs. Simulating never changes your accounts or transactions.
        </p>
      </div>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:items-start">
        <div className="space-y-6">
      <ScenarioForm
        values={values}
        errors={errors}
        busy={busy}
        onChange={setValues}
        onEvaluate={() => {
          void evaluate();
        }}
        onSave={() => {
          void save();
        }}
      />
      {notice ? (
        <p role="status" className="text-sm text-emerald-300">
          {notice}
        </p>
      ) : null}
      <InlineError error={error} />
      <SavedScenarios
        scenarios={scenarios}
        includeArchived={includeArchived}
        busyId={busyId}
        error={listError}
        onIncludeArchived={setIncludeArchived}
        onEvaluate={(scenario) => {
          void evaluateSaved(scenario);
        }}
        onLoad={(scenario) => {
          setValues(formFromScenario(scenario));
          setErrors({});
          setNotice(`Loaded “${scenario.title}” into the form.`);
        }}
        onArchive={(scenario) => {
          void archive(scenario);
        }}
      />
        </div>
        <div className="space-y-6">
      {shown ? (
        <SimulationResults key={shown.key} simulation={shown.simulation} title={shown.title} />
      ) : null}
          {shown ? null : (
            <EmptyState
              icon={<SimulatorIcon className="h-5 w-5" />}
              title="See the impact before you spend"
              description="Enter a price (or tap a quick amount) and a date, then Simulate to compare Safe-to-Spend before and after."
            />
          )}
        </div>
      </div>
    </div>
  );
}
