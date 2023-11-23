import type {
  AnalysisDetail,
  AnalysisSummary,
  LineageDetail,
} from "../types";

export const API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/+$/, "");

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API_BASE + path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError("Cannot reach the analysis service", 0, "network_error");
  }

  if (!response.ok) {
    let code = "http_error";
    let message = "Request failed with status " + String(response.status);
    try {
      const body = (await response.json()) as {
        error?: { code?: string; message?: string };
      };
      if (body.error) {
        code = body.error.code ?? code;
        message = body.error.message ?? message;
      }
    } catch {
      code = "invalid_error_body";
    }
    throw new ApiError(message, response.status, code);
  }

  return (await response.json()) as T;
}

export class AnalysisClient {
  constructor(private readonly baseUrl: string = API_BASE) {}

  analyze(repoPath: string, maxCommits?: number): Promise<AnalysisSummary> {
    const payload: { repo_path: string; max_commits?: number } = {
      repo_path: repoPath,
    };
    if (maxCommits !== undefined) {
      payload.max_commits = maxCommits;
    }
    return request<AnalysisSummary>(this.baseUrl + "/api/analyze", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  getAnalysis(analysisId: string): Promise<AnalysisDetail> {
    return request<AnalysisDetail>(this.baseUrl + "/api/analysis/" + analysisId);
  }

  getLineage(analysisId: string, lineageId: string): Promise<LineageDetail> {
    return request<LineageDetail>(
      this.baseUrl +
        "/api/analysis/" +
        analysisId +
        "/lineage/" +
        encodeURIComponent(lineageId),
    );
  }
}

export const analysisClient = new AnalysisClient();
