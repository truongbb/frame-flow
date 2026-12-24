import type { ApiLike } from "@/lib/api/api-like";
import type { Project, ProjectCreate, ProjectSummary } from "@/lib/api/types";

export function listProjects(api: ApiLike, activity?: "downloading" | "rendering" | null): Promise<Project[]> { return api.get<Project[]>(`/projects${activity ? `?activity=${activity}` : ""}`); }
export function getProject(api: ApiLike, id: string): Promise<Project> { return api.get<Project>(`/projects/${encodeURIComponent(id)}`); }
export function createProject(api: ApiLike, body: ProjectCreate): Promise<Project> { return api.post<Project>("/projects", body); }
export function getProjectSummary(api: ApiLike, id: string): Promise<ProjectSummary> { return api.get<ProjectSummary>(`/projects/${encodeURIComponent(id)}/summary`); }
