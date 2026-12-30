import type { ApiLike } from "@/lib/api/api-like";
import { isApiError } from "@/lib/api/errors";
import type { Project, ProjectCreate, ProjectMoved, ProjectSummary, ProjectView } from "@/lib/api/types";

export type { ProjectView };

/** The project folder cannot be found, so nothing can be done with it except locate or delete it. */
export function isProjectMissing(p: Partial<Pick<ProjectView, "available">>): boolean { return p.available === false; }
export function isFolderMissingError(e: unknown): boolean { return isApiError(e, "PROJECT_FOLDER_MISSING"); }

export function listProjects(api: ApiLike, activity?: "downloading" | "rendering" | null): Promise<ProjectView[]> { return api.get<ProjectView[]>(`/projects${activity ? `?activity=${activity}` : ""}`); }
export function getProject(api: ApiLike, id: string): Promise<ProjectView> { return api.get<ProjectView>(`/projects/${encodeURIComponent(id)}`); }
export function createProject(api: ApiLike, body: ProjectCreate): Promise<Project> { return api.post<Project>("/projects", body); }
export function getProjectSummary(api: ApiLike, id: string): Promise<ProjectSummary> { return api.get<ProjectSummary>(`/projects/${encodeURIComponent(id)}/summary`); }
/** Opens a project folder the user moved; with `project_id` it reconnects that registered project to the folder. */
export function openProject(api: ApiLike, body: { root_path: string; project_id?: string }): Promise<ProjectView> { return api.post<ProjectView>("/projects/open", body); }
/** Moves the project folder INTO `destination`; can take minutes when it copies across disks. */
export function moveProject(api: ApiLike, id: string, destination: string): Promise<ProjectMoved> { return api.post<ProjectMoved>(`/projects/${encodeURIComponent(id)}/move`, { destination }); }
