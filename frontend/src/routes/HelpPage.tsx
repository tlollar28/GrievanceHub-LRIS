import styles from './pages.module.css'

export function HelpPage() {
  return (
    <section className={styles.page} aria-labelledby="help-heading">
      <h1 id="help-heading">Help</h1>
      <p>
        GrievanceHub is an AI-first steward workspace. Start on the Dashboard,
        attach supported files or photos, and create a case only when you choose
        Create Case from Context.
      </p>
      <p>
        The global Ask the AI chat is not a case. It now keeps durable, private
        Chat History for the current steward session. Case Ask the AI stays with
        that case and is never mixed into unrelated global chats.
      </p>
      <p>
        Press Ctrl or Cmd + K to open the command palette. Search cases from the
        Cases page or the existing top search bar. Chat History lives on the
        Dashboard. Photos and files become case evidence only after explicit
        conversion or a case upload.
      </p>
      <p>
        Analysis Reports and Grievances are created only by their Generate
        actions. Save remains explicit. Unsaved grievance edits warn before
        leaving the review window.
      </p>
    </section>
  )
}
