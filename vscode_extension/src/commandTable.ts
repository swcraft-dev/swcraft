// The SWCraft commands: each command id and the one controller call it makes. vscode-free, so it
// runs under plain `node --test`; commands.ts registers the table in one loop and hands it its
// controllers, each read when a command runs.

import type { BuildFlow } from "./buildFlow";
import type { CheckModelFlow } from "./checkModelFlow";
import type { DiagramsPress } from "./diagramsPress";
import type { EditorHealth } from "./editorHealth";
import type { ExchangeFlows } from "./exchangeFlows";
import type { ExtensionLinks, LinksGuideChannel } from "./extensionLinks";
import type { GuideSession } from "./guideServer";
import type { ImpactView } from "./impactView";
import type { OnboardProject } from "./onboardProject";
import type { ReportRuns } from "./reportRuns";
import type { ResourceView } from "./resourceView";
import type { ReviewTabs } from "./reviewTabs";
import type { TestTablesPress } from "./testTablesPress";
import type { ToolchainRun } from "./toolchainRun";
import type { TraceLinks } from "./traceLinks";
import type { UuidHelp } from "./uuidHelp";

/** One registered command: its id and what it runs with the arguments VS Code hands it. */
export interface CommandEntry {
  id: string;
  run: (...args: unknown[]) => unknown;
}

/**
 * The controllers the table calls, each named by the methods it calls. `traceLinks` is
 * `undefined` until `registerCommands()` builds it; *G* is the guide's channel.
 */
export interface CommandControllers<G extends LinksGuideChannel> {
  buildFlow: Pick<BuildFlow, "buildCommand">;
  checkModelFlow: Pick<CheckModelFlow<unknown>, "checkModelCommand">;
  diagramsPress: Pick<DiagramsPress, "press" | "showInDiagram">;
  testTablesPress: Pick<TestTablesPress, "press">;
  reportRuns: Pick<ReportRuns, "experiment" | "changeReport" | "metrics">;
  exchangeFlows: Pick<
    ExchangeFlows<unknown>,
    "exportComponent" | "importComponent" | "importRequirements"
  >;
  onboardProject: Pick<OnboardProject, "run">;
  editorHealth: Pick<EditorHealth, "checkEditorTooling">;
  toolchainRun: Pick<ToolchainRun, "run">;
  extensionLinks: Pick<ExtensionLinks<never>, "openGuide">;
  resourceView: Pick<ResourceView, "press" | "open">;
  impactView: Pick<ImpactView, "ask" | "refresh" | "open">;
  reviewTabs: Pick<ReviewTabs, "reviewOpenCommand" | "reviewRefreshCommand">;
  uuidHelp: Pick<UuidHelp, "assignAll" | "assignElement" | "renewElement">;
  traceLinks:
    | Pick<
        TraceLinks,
        | "traceMarkStrongCommand"
        | "traceClearCommand"
        | "traceApplyCommand"
        | "traceOpenReportCommand"
        | "traceOpenProposalsCommand"
        | "traceAcceptCommand"
        | "traceRejectCommand"
        | "traceUndoRejectCommand"
        | "traceOpenElementCommand"
        | "traceChooseElementCommand"
        | "traceNewSearchCommand"
        | "traceChooseModeCommand"
        | "traceOtherElementCommand"
        | "traceOpenRequirementCommand"
        | "traceRemoveChoiceCommand"
      >
    | undefined;
  guide: { session: GuideSession; channel: G };
}

/**
 * Every SWCraft command, in registration order, each a call of one controller method read off
 * *controllers* when the command runs, never when the table is built.
 */
export function commandTable<G extends LinksGuideChannel>(
  controllers: CommandControllers<G>,
): readonly CommandEntry[] {
  const c = controllers;
  return [
    { id: "swcraft.build", run: () => c.buildFlow.buildCommand() },
    { id: "swcraft.checkModel", run: () => c.checkModelFlow.checkModelCommand() },
    // `swcraft.diagrams` and `swcraft.impact` take one optional argument, what a CodeLens
    // passes; their other callers pass none, the panel's `TreeItem` (refused by the decoder),
    // the editor menu's `Uri` or the Impact view's row (`impactQuestion`). The *impact* lens
    // passes a second, its document's `Uri`, for the save-first check.
    { id: "swcraft.diagrams", run: (arg) => c.diagramsPress.press(arg) },
    // The editor menu and the palette pass none (the active editor's element); the *diagram*
    // lens of an element without a page of its own passes `{file, name}`.
    { id: "swcraft.showInDiagram", run: (arg) => c.diagramsPress.showInDiagram(arg) },
    { id: "swcraft.testTables", run: () => c.testTablesPress.press() },
    // Assign UUIDs over the whole model from the panel; the two element commands, hidden from
    // the palette, take the `{layer, identity}` the *assign UUIDs* lens and the duplicate-UUID
    // quick fix pass.
    { id: "swcraft.assignUuids", run: () => c.uuidHelp.assignAll() },
    { id: "swcraft.assignElementUuids", run: (arg) => c.uuidHelp.assignElement(arg) },
    { id: "swcraft.renewElementUuids", run: (arg) => c.uuidHelp.renewElement(arg) },
    { id: "swcraft.exportComponent", run: () => c.exchangeFlows.exportComponent() },
    { id: "swcraft.importComponent", run: () => c.exchangeFlows.importComponent() },
    { id: "swcraft.importRequirements", run: () => c.exchangeFlows.importRequirements() },
    { id: "swcraft.experimentAllocation", run: () => c.reportRuns.experiment("allocation") },
    { id: "swcraft.experimentTrace", run: () => c.reportRuns.experiment("trace") },
    // The Trace Links view's own commands, hidden from the palette. Each resolves the project
    // first; Apply and the listing behind the choice spawn the toolchain.
    { id: "swcraft.traceMarkStrong", run: () => c.traceLinks?.traceMarkStrongCommand() },
    { id: "swcraft.traceClear", run: () => c.traceLinks?.traceClearCommand() },
    { id: "swcraft.traceApply", run: () => c.traceLinks?.traceApplyCommand() },
    { id: "swcraft.traceOpenReport", run: () => c.traceLinks?.traceOpenReportCommand() },
    { id: "swcraft.traceOpenProposals", run: () => c.traceLinks?.traceOpenProposalsCommand() },
    { id: "swcraft.traceAccept", run: (node) => c.traceLinks?.traceAcceptCommand(node) },
    { id: "swcraft.traceReject", run: (node) => c.traceLinks?.traceRejectCommand(node) },
    { id: "swcraft.traceUndoReject", run: (node) => c.traceLinks?.traceUndoRejectCommand(node) },
    {
      id: "swcraft.traceOpenElement",
      run: (node) => c.traceLinks?.traceOpenElementCommand(node),
    },
    {
      id: "swcraft.traceChooseElement",
      run: (node) => c.traceLinks?.traceChooseElementCommand(node),
    },
    { id: "swcraft.traceNewSearch", run: () => c.traceLinks?.traceNewSearchCommand() },
    { id: "swcraft.traceChooseMode", run: (node) => c.traceLinks?.traceChooseModeCommand(node) },
    {
      id: "swcraft.traceOtherElement",
      run: (node) => c.traceLinks?.traceOtherElementCommand(node),
    },
    {
      id: "swcraft.traceOpenRequirement",
      run: (node) => c.traceLinks?.traceOpenRequirementCommand(node),
    },
    {
      id: "swcraft.traceRemoveChoice",
      run: (node) => c.traceLinks?.traceRemoveChoiceCommand(node),
    },
    // The read-only commands: `resource-report` fills the Resources view and opens its report;
    // `change-report` (HEAD vs. the working tree) opens its report; `impact` asks about the
    // active editor's element (or the lens's or the row's) and fills the Impact view.
    { id: "swcraft.changeReport", run: () => c.reportRuns.changeReport() },
    { id: "swcraft.impact", run: (arg, lensUri) => c.impactView.ask(arg, lensUri) },
    // The Impact view's ↻ asks the shown question again; a row's click runs nothing.
    { id: "swcraft.impactRefresh", run: () => c.impactView.refresh() },
    { id: "swcraft.impactOpen", run: (node) => c.impactView.open(node) },
    { id: "swcraft.resourceReport", run: () => c.resourceView.press({ report: true }) },
    // Architecture Metrics: its revisions from `swcraft.metricsSince` (HEAD when empty).
    { id: "swcraft.metrics", run: () => c.reportRuns.metrics() },
    // The Resources view's ↻ is Resource Report's run with no file and no tab.
    { id: "swcraft.resourcesRefresh", run: () => c.resourceView.press({ report: false }) },
    { id: "swcraft.resourcesOpen", run: (node) => c.resourceView.open(node) },
    { id: "swcraft.onboardProject", run: () => c.onboardProject.run() },
    { id: "swcraft.checkEditorTooling", run: () => c.editorHealth.checkEditorTooling() },
    // The one command whose child is not expected to exit, hence `GuideSession`; it is handed
    // the guide's own channel, never the shared one.
    {
      id: "swcraft.openGuide",
      run: (arg) => c.extensionLinks.openGuide(c.guide.session, c.guide.channel, arg),
    },
    // The two toolchain commands, by mode.
    { id: "swcraft.installToolchain", run: () => c.toolchainRun.run("install") },
    { id: "swcraft.updateToolchain", run: () => c.toolchainRun.run("update") },
    // The Pending Change Sets view's two commands.
    { id: "swcraft.reviewOpen", run: (node) => c.reviewTabs.reviewOpenCommand(node) },
    { id: "swcraft.reviewRefresh", run: () => c.reviewTabs.reviewRefreshCommand() },
  ];
}
