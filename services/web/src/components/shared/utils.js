import { getAuth, refreshSession } from '../../api';

export const ROLE_PRIORITY = {
  student: 1,
  faculty: 2,
  admin: 3,
};

export const MATERIAL_CATEGORIES = [
  { id: 'lecture_notes', label: 'Lecture Notes' },
  { id: 'slides', label: 'Slides' },
  { id: 'reference', label: 'Reference' },
  { id: 'lab', label: 'Lab Manual' },
  { id: 'assignment', label: 'Assignment' },
  { id: 'syllabus', label: 'Syllabus' },
];

export function fmtBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

export function rolePriority(role) {
  return ROLE_PRIORITY[String(role || '').toLowerCase()] || 0;
}

export function roleLabel(role) {
  const r = String(role || '').toLowerCase();
  if (r === 'admin') return 'Admin Official';
  if (r === 'faculty') return 'Faculty';
  if (r === 'student') return 'Student';
  return 'Starter Pack';
}

export function canManageResource(actorRole, ownerRole, locked = false) {
  const a = rolePriority(actorRole);
  const o = rolePriority(ownerRole);
  if (a >= ROLE_PRIORITY.admin) return true;
  if (locked) return false;
  if (a === ROLE_PRIORITY.faculty) return o < ROLE_PRIORITY.admin;
  return false;
}

export function categoryLabel(id) {
  const found = MATERIAL_CATEGORIES.find((c) => c.id === id);
  return found ? found.label : String(id || 'Reference').replace(/_/g, ' ');
}

export function lessonStatusBadge(status) {
  const s = String(status || '').toLowerCase();
  if (s === 'published') return { background: '#dcfce7', color: '#166534' };
  if (s === 'failed') return { background: '#fee2e2', color: '#991b1b' };
  if (s === 'building') return { background: '#dbeafe', color: '#1e40af' };
  return { background: '#fef3c7', color: '#92400e' };
}

export function priorityBadgeStyle(ownerRole, locked = false) {
  const r = String(ownerRole || '').toLowerCase();
  if (r === 'admin' || locked) return { background: '#fee2e2', color: '#8b1e24', border: '1px solid #fca5a5' };
  if (r === 'faculty') return { background: '#ede9fe', color: '#5b21b6', border: '1px solid #c4b5fd' };
  if (r === 'student') return { background: '#dbeafe', color: '#1e40af', border: '1px solid #93c5fd' };
  return { background: '#f1f5f9', color: '#475569', border: '1px solid #cbd5e1' };
}

export function studentStatusStyle(status) {
  if (status === 'On track') return { background: '#dcfce7', color: '#166534' };
  if (status === 'Needs support') return { background: '#fee2e2', color: '#991b1b' };
  return { background: '#f1f5f9', color: '#475569' };
}

export async function downloadAuthenticated(url, filename, retry = true) {
  const { accessToken } = getAuth();
  const resp = await fetch(url, {
    credentials: 'same-origin',
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
  });
  if (resp.status === 401 && retry) {
    const refreshed = await refreshSession();
    if (refreshed) {
      return downloadAuthenticated(url, filename, false);
    }
  }
  if (!resp.ok) {
    throw new Error(`Download failed (HTTP ${resp.status})`);
  }
  const blob = await resp.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objUrl;
  a.download = filename || 'material';
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(objUrl);
}
