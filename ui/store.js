// What the page knows and which view it is on. Kept in one place so every module reads the same.

export const ctx = {
  state: null,        // the last full /api/state
  v: -1,              // its version: /api/state?v= answers "unchanged" until something changes
  route: null,        // which view is open (app.js readHash)
  jobId: null,        // the job whose details are open
  courseKey: null,    // the course last open
  detail: null,       // /api/jobs/<id> of that job
  courseList: null,   // /api/course-list: the course tabs
  courses: null,      // course key -> /api/courses/<key> plus its documents
};

// set by app.js: modules ask for a repaint or a fresh poll without importing app.js
export const hooks = { render() {}, poll() {}, select() {} };
