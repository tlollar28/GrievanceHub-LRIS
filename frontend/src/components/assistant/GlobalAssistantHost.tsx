import { type ReactNode, useEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { ConfirmActionDialog } from '../ConfirmActionDialog'
import { useModalDialogFocus } from '../useModalDialogFocus'
import { AssistantConversationSurface } from './AssistantConversationSurface'
import {
  GlobalAssistantSessionProvider,
} from './GlobalAssistantContext'
import { useGlobalAssistantSession } from './useGlobalAssistantSession'
import styles from './GlobalAssistantHost.module.css'

function GlobalAssistantChrome({ children }: { children: ReactNode }) {
  const session = useGlobalAssistantSession()
  const location = useLocation()
  const onDashboard = location.pathname === '/dashboard'
  const close = session.closeAssistant
  const dialogRef = useModalDialogFocus({
    open: session.assistantOpen,
    onClose: close,
    escapeDisabled: session.pendingSessionAction !== null,
  })

  useEffect(() => {
    session.closeAssistant()
    // Close only when navigation changes; the stable provider retains content.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname])

  return (
    <>
      {children}
      <button
        type="button"
        className={styles.trigger}
        aria-haspopup={onDashboard ? undefined : 'dialog'}
        aria-expanded={onDashboard ? undefined : session.assistantOpen}
        aria-controls={
          onDashboard ? 'dashboard-assistant-message' : 'global-assistant-panel'
        }
        onClick={session.openAssistant}
      >
        Ask the AI
      </button>

      {session.assistantOpen ? (
        <div
          className={styles.backdrop}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) close()
          }}
        >
          <div
            ref={dialogRef}
            id="global-assistant-panel"
            className={styles.panel}
            role="dialog"
            aria-modal="true"
            aria-labelledby="global-assistant-title"
            aria-describedby="global-assistant-panel-description"
            tabIndex={-1}
          >
            <p id="global-assistant-panel-description" className={styles.visuallyHidden}>
              The same assistant session shown on the Dashboard.
            </p>
            <AssistantConversationSurface
              variant="floating"
              titleId="global-assistant-title"
              inputId="global-assistant-message"
              fileInputTestId="global-assistant-file-input"
              onClose={close}
            />
          </div>
        </div>
      ) : null}

      <span className={styles.visuallyHidden} role="status" aria-live="polite">
        {session.announcement}
      </span>
      <ConfirmActionDialog
        open={session.pendingSessionAction === 'discard'}
        title="Discard this conversation?"
        description="This will permanently remove the current AI conversation and its attachments from Chat History. Nothing will be saved to a case."
        dismissLabel="Keep Conversation"
        confirmLabel="Discard Conversation"
        busyLabel="Discarding…"
        destructive
        busy={session.sessionActionBusy}
        onDismiss={session.dismissPendingSessionAction}
        onConfirm={session.confirmPendingSessionAction}
      />
      <ConfirmActionDialog
        open={session.pendingSessionAction === 'duplicate'}
        title="Attach this file again?"
        description="This file looks like it is already attached to the conversation. Attach it anyway, or keep the existing copy."
        dismissLabel="Keep Existing"
        confirmLabel="Attach Anyway"
        busyLabel="Attaching…"
        busy={session.sessionActionBusy}
        onDismiss={session.dismissPendingSessionAction}
        onConfirm={session.confirmPendingSessionAction}
      />
    </>
  )
}

export function GlobalAssistantHost({ children }: { children: ReactNode }) {
  return (
    <GlobalAssistantSessionProvider>
      <GlobalAssistantChrome>{children}</GlobalAssistantChrome>
    </GlobalAssistantSessionProvider>
  )
}
