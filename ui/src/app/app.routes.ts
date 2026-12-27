import { Routes } from '@angular/router';

export const APP_ROUTES: Routes = [
  { path: '', pathMatch: 'full', redirectTo: 'overview' },
  {
    path: 'overview',
    title: 'Overview · Engineering Intelligence',
    loadComponent: () => import('./features/overview/overview.page').then((m) => m.OverviewPageComponent),
  },
  {
    path: 'anchors',
    title: 'Anchors & IDE · Engineering Intelligence',
    loadComponent: () => import('./features/anchors/anchors.page').then((m) => m.AnchorsPageComponent),
  },
  {
    path: 'decision-package',
    title: 'Decision Package · Engineering Intelligence',
    loadComponent: () =>
      import('./features/decision-package/decision-package.page').then((m) => m.DecisionPackagePageComponent),
  },
  {
    path: 'approvals',
    title: 'Approvals · Engineering Intelligence',
    loadComponent: () => import('./features/approvals/approvals.page').then((m) => m.ApprovalsPageComponent),
  },
  {
    path: 'findings',
    title: 'Findings · Engineering Intelligence',
    loadComponent: () => import('./features/findings/findings.page').then((m) => m.FindingsPageComponent),
  },
  {
    path: 'copilot',
    title: 'Copilot · Engineering Intelligence',
    loadComponent: () => import('./features/copilot/copilot.page').then((m) => m.CopilotPageComponent),
  },
  {
    path: 'pipelines',
    title: 'Pipelines · Engineering Intelligence',
    loadComponent: () => import('./features/pipelines/pipelines.page').then((m) => m.PipelinesPageComponent),
  },
  {
    path: 'policy-documents',
    title: 'Policy Documents · Engineering Intelligence',
    loadComponent: () =>
      import('./features/policy-documents/policy-documents.page').then((m) => m.PolicyDocumentsPageComponent),
  },
  {
    path: 'audit',
    title: 'Audit · Engineering Intelligence',
    loadComponent: () => import('./features/audit/audit.page').then((m) => m.AuditPageComponent),
  },
  { path: '**', redirectTo: 'overview' },
];

export interface ConsoleTab {
  path: string;
  label: string;
}

export const CONSOLE_TABS: readonly ConsoleTab[] = [
  { path: 'overview', label: 'Overview' },
  { path: 'anchors', label: 'Anchors & IDE' },
  { path: 'decision-package', label: 'Decision Package' },
  { path: 'approvals', label: 'Approvals' },
  { path: 'findings', label: 'Findings' },
  { path: 'copilot', label: 'Copilot' },
  { path: 'pipelines', label: 'Pipelines' },
  { path: 'policy-documents', label: 'Policy Documents' },
  { path: 'audit', label: 'Audit' },
];
