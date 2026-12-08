import type { OfficialLawEvidence } from '../api/client';

export interface LegalRisk {
  id: string;
  clauseName: string;
  severity: 'high' | 'medium' | 'low';
  category: string;
  summary: string;
  originalText: string;
  recommendation: string;
  analysisDetail: string;
  lawEvidence?: OfficialLawEvidence | null;
  remedyCost: 'High' | 'Medium' | 'Low';
}

export interface ContractData {
  title: string;
  type: string;
  lastUpdated: string;
  fullText: string;
  maskedText?: string | null;
  risks: LegalRisk[];
}
