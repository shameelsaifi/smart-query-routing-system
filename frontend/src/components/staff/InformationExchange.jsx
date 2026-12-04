
import { useEffect, useState } from 'react'

import {
  getInformationExchange,
  submitInformationReply,
  downloadInformationReplyAttachment,
} from '../../services/ticketService'

import {
  ATTACHMENT_ACCEPT,
  MAX_ATTACHMENT_BYTES,
  validateSelectedFile,
  saveAttachmentDownload,
} from '../../services/studentAttachmentService'


const MAX_REPLY_FILES = 5
const MAX_REPLY_MESSAGE_LENGTH = 5000


function formatDate(value) {
  if (!value) return 'Time unavailable'

  const date = new Date(value)

  if (Number.isNaN(date.getTime())) {
    return 'Time unavailable'
  }

  return date.toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}


function formatFileSize(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return 'Size unavailable'
  }

  if (bytes < 1024) {
    return `${bytes} B`
  }

  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`
  }

  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}


function InformationExchange({
  accessToken,
  ticketNumber,
}) {
  const [state, setState] = useState(null)

  const [replyMessage, setReplyMessage] = useState('')
  const [selectedFiles, setSelectedFiles] = useState([])

  const [submitState, setSubmitState] = useState({
    loading: false,
    error: '',
    success: '',
  })

  const [downloadState, setDownloadState] = useState({})

  const requestKey = JSON.stringify([
    accessToken,
    ticketNumber,
  ])

  const current =
    state?.key === requestKey
      ? state
      : null


  useEffect(() => {
    const controller = new AbortController()

    getInformationExchange(
      accessToken,
      ticketNumber,
      controller.signal,
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setState({
            key: requestKey,
            data,
          })
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setState({
            key: requestKey,
            error:
              error.message
              || 'Information exchange could not be loaded.',
          })
        }
      })

    return () => controller.abort()
  }, [
    accessToken,
    ticketNumber,
    requestKey,
  ])


  useEffect(() => {
    setReplyMessage('')
    setSelectedFiles([])

    setSubmitState({
      loading: false,
      error: '',
      success: '',
    })

    setDownloadState({})
  }, [requestKey])


  function handleFileSelection(event) {
    const selected = Array.from(
      event.target.files || [],
    )

    // Clear the input so the same file can be selected again if needed.
    event.target.value = ''

    if (selected.length === 0) {
      return
    }

    if (selected.length > MAX_REPLY_FILES) {
      setSelectedFiles([])

      setSubmitState({
        loading: false,
        error: `You can attach a maximum of ${MAX_REPLY_FILES} files.`,
        success: '',
      })

      return
    }

    try {
      selected.forEach((file) => {
        validateSelectedFile(file)
      })

      setSelectedFiles(selected)

      setSubmitState((previous) => ({
        ...previous,
        error: '',
        success: '',
      }))
    } catch (error) {
      setSelectedFiles([])

      setSubmitState({
        loading: false,
        error:
          error.message
          || 'One of the selected files is not supported.',
        success: '',
      })
    }
  }


  function removeSelectedFile(index) {
    setSelectedFiles((previous) =>
      previous.filter((_, fileIndex) => fileIndex !== index),
    )

    setSubmitState((previous) => ({
      ...previous,
      error: '',
    }))
  }


  async function handleSubmitReply(event) {
    event.preventDefault()

    if (submitState.loading) {
      return
    }

    if (!replyMessage.trim()) {
      setSubmitState({
        loading: false,
        error: 'Please enter the requested information.',
        success: '',
      })

      return
    }

    if (replyMessage.length > MAX_REPLY_MESSAGE_LENGTH) {
      setSubmitState({
        loading: false,
        error: 'Your reply must be 5000 characters or fewer.',
        success: '',
      })

      return
    }

    if (selectedFiles.length > MAX_REPLY_FILES) {
      setSubmitState({
        loading: false,
        error: `You can attach a maximum of ${MAX_REPLY_FILES} files.`,
        success: '',
      })

      return
    }

    setSubmitState({
      loading: true,
      error: '',
      success: '',
    })

    try {
      const result = await submitInformationReply(
        accessToken,
        ticketNumber,
        replyMessage,
        selectedFiles,
      )

      setReplyMessage('')
      setSelectedFiles([])

      // Hide the form immediately after a successful submission.
      setState((previous) => {
        if (
          previous?.key !== requestKey
          || !previous.data
        ) {
          return previous
        }

        return {
          ...previous,
          data: {
            ...previous.data,
            can_reply: false,
            ticket_status:
              result?.ticket_status || 'IN_PROGRESS',
          },
        }
      })

      setSubmitState({
        loading: false,
        error: '',
        success: (
          'Your additional information has been submitted to the assigned department.'
        ),
      })

      // Reload the timeline to display the submitted reply and attachments.
      try {
        const refreshed = await getInformationExchange(
          accessToken,
          ticketNumber,
        )

        setState((previous) => {
          if (previous?.key !== requestKey) {
            return previous
          }

          return {
            key: requestKey,
            data: refreshed,
          }
        })
      } catch {
        // The submission succeeded; retain the success message
        // even if refreshing the timeline temporarily fails.
      }
    } catch (error) {
      setSubmitState({
        loading: false,
        error:
          error.message
          || 'Additional information could not be submitted. Please try again.',
        success: '',
      })
    }
  }


  async function handleDownload(attachment) {
    const attachmentId = attachment?.attachment_id

    if (!attachmentId) {
      return
    }

    setDownloadState((previous) => ({
      ...previous,
      [attachmentId]: 'loading',
    }))

    try {
      const blob = await downloadInformationReplyAttachment(
        accessToken,
        ticketNumber,
        attachmentId,
      )

      if (
        !(blob instanceof Blob)
        || blob.size !== attachment.file_size
      ) {
        throw new Error(
          'The downloaded attachment could not be verified.',
        )
      }

      saveAttachmentDownload(
        blob,
        attachment.file_name || 'attachment',
      )

      setDownloadState((previous) => ({
        ...previous,
        [attachmentId]: 'done',
      }))
    } catch (error) {
      setDownloadState((previous) => ({
        ...previous,
        [attachmentId]:
          error.message
          || 'Attachment download failed. Please retry.',
      }))
    }
  }


  if (current === null) {
    return (
      <section className="mt-5 border-t border-slate-200 pt-5">
        <p className="text-xs text-slate-500">
          Loading information exchange...
        </p>
      </section>
    )
  }


  if (current.error) {
    return (
      <section className="mt-5 border-t border-slate-200 pt-5">
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700">
          {current.error}
        </div>
      </section>
    )
  }


  const items = Array.isArray(current.data?.items)
    ? current.data.items
    : []

  const isStudent =
    current.data?.viewer_role === 'STUDENT'

  // The backend is authoritative about whether a reply is allowed.
  const canReply =
    isStudent
    && current.data?.can_reply === true

  const waitingForDelivery =
    isStudent
    && current.data?.ticket_status === 'NEEDS_INFORMATION'
    && !canReply


  if (
    items.length === 0
    && !canReply
    && !waitingForDelivery
    && !submitState.success
  ) {
    return null
  }


  return (
    <section className="mt-5 border-t border-slate-200 pt-5">

      {/* Section heading */}
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-bold text-slate-900">
            Information exchange
          </h3>

          <p className="mt-1 text-[10px] text-slate-500">
            Delivered information requests and student follow-up replies.
          </p>
        </div>

        <span className="rounded-full bg-violet-50 px-2.5 py-1 text-[9px] font-bold text-violet-700">
          {items.length} message{items.length === 1 ? '' : 's'}
        </span>
      </div>


      {/* Message timeline */}
      <div className="mt-4 space-y-3">
        {items.map((item) => {
          const studentReply =
            item.direction === 'STUDENT_TO_STAFF'

          const attachments = Array.isArray(item.attachments)
            ? item.attachments
            : []

          return (
            <article
              key={item.event_id}
              className={
                'rounded-xl border p-4 '
                + (
                  studentReply
                    ? 'border-blue-200 bg-blue-50/70'
                    : 'border-amber-200 bg-amber-50/70'
                )
              }
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p
                    className={
                      'text-[10px] font-bold '
                      + (
                        studentReply
                          ? 'text-blue-800'
                          : 'text-amber-800'
                      )
                    }
                  >
                    {studentReply
                      ? 'Student follow-up'
                      : 'Information requested'}
                  </p>

                  <p className="mt-1 text-[10px] font-semibold text-slate-700">
                    {item.author_name
                      || (
                        studentReply
                          ? 'Student'
                          : 'University Staff'
                      )}
                  </p>
                </div>

                <div className="text-right text-[9px] text-slate-500">
                  <p>
                    {item.channel === 'WEB'
                      ? 'WEB PORTAL'
                      : item.channel || 'GMAIL'}
                  </p>

                  <p className="mt-1">
                    {formatDate(item.created_at)}
                  </p>
                </div>
              </div>


              {item.message && (
                <p className="mt-3 whitespace-pre-wrap break-words text-[11px] leading-5 text-slate-700">
                  {item.message}
                </p>
              )}


              {/* Reply attachments */}
              {attachments.length > 0 && (
                <div className="mt-3 space-y-2">
                  <p className="text-[10px] font-semibold text-slate-600">
                    Attached files ({attachments.length})
                  </p>

                  {attachments.map((attachment) => {
                    const downloadStatus =
                      downloadState[attachment.attachment_id]

                    return (
                      <div
                        key={attachment.attachment_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2"
                      >
                        <div className="min-w-0">
                          <p className="break-all text-[10px] font-semibold text-slate-700">
                            {attachment.file_name}
                          </p>

                          <p className="text-[9px] text-slate-500">
                            {formatFileSize(attachment.file_size)}
                          </p>
                        </div>

                        <button
                          type="button"
                          onClick={() => handleDownload(attachment)}
                          disabled={downloadStatus === 'loading'}
                          className="rounded-lg border border-slate-300 px-3 py-1.5 text-[10px] font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          {downloadStatus === 'loading'
                            ? 'Downloading...'
                            : downloadStatus === 'done'
                              ? 'Download again'
                              : 'Download'}
                        </button>

                        {downloadStatus
                          && downloadStatus !== 'loading'
                          && downloadStatus !== 'done'
                          && (
                            <p
                              role="alert"
                              className="w-full text-[10px] text-rose-700"
                            >
                              {downloadStatus}
                            </p>
                          )}
                      </div>
                    )
                  })}
                </div>
              )}
            </article>
          )
        })}
      </div>


      {/* Submission result */}
      {submitState.success && (
        <p
          role="status"
          className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800"
        >
          {submitState.success}
        </p>
      )}


      {/* Waiting for email delivery */}
      {waitingForDelivery && (
        <p className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
          The reply form will become available after the latest information request has been delivered.
        </p>
      )}


      {/* Student reply form */}
      {canReply && (
        <form
          onSubmit={handleSubmitReply}
          className="mt-5 rounded-xl border border-blue-200 bg-blue-50/50 p-4"
        >
          <div>
            <h4 className="text-xs font-bold text-slate-900">
              Submit additional information
            </h4>

            <p className="mt-1 text-[10px] leading-5 text-slate-600">
              Reply to the department's latest request. You can include a message and supporting documents or images.
            </p>
          </div>


          {/* Reply message */}
          <label
            htmlFor="information-reply-message"
            className="mt-4 block text-[10px] font-semibold text-slate-700"
          >
            Your reply
          </label>

          <textarea
            id="information-reply-message"
            value={replyMessage}
            onChange={(event) => {
              setReplyMessage(event.target.value)

              setSubmitState((previous) => ({
                ...previous,
                error: '',
                success: '',
              }))
            }}
            maxLength={MAX_REPLY_MESSAGE_LENGTH}
            rows={4}
            required
            placeholder="Enter the requested information here..."
            className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-xs leading-5 text-slate-800 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
          />

          <p className="mt-1 text-right text-[9px] text-slate-500">
            {replyMessage.length}/{MAX_REPLY_MESSAGE_LENGTH} characters
          </p>


          {/* Attachment selection */}
          <label
            htmlFor="information-reply-files"
            className="mt-4 block text-[10px] font-semibold text-slate-700"
          >
            Supporting documents or images (optional)
          </label>

          <input
            id="information-reply-files"
            type="file"
            multiple
            accept={ATTACHMENT_ACCEPT}
            onChange={handleFileSelection}
            className="mt-1 block w-full rounded-xl border border-slate-300 bg-white p-2 text-[10px] text-slate-700 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-[10px] file:font-semibold"
          />

          <p className="mt-1 text-[9px] text-slate-500">
            PDF, PNG, JPG or JPEG. Maximum {MAX_REPLY_FILES} files, {formatFileSize(MAX_ATTACHMENT_BYTES)} each.
          </p>


          {/* Selected files */}
          {selectedFiles.length > 0 && (
            <ul className="mt-3 space-y-1.5">
              {selectedFiles.map((file, index) => (
                <li
                  key={`${file.name}-${file.size}-${index}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white px-3 py-2"
                >
                  <span className="break-all text-[10px] text-slate-700">
                    {file.name}
                    <span className="ml-1 text-slate-500">
                      ({formatFileSize(file.size)})
                    </span>
                  </span>

                  <button
                    type="button"
                    onClick={() => removeSelectedFile(index)}
                    disabled={submitState.loading}
                    className="text-[10px] font-semibold text-rose-700 hover:underline disabled:opacity-50"
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}


          {/* Submission error */}
          {submitState.error && (
            <p
              role="alert"
              className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-[10px] text-rose-700"
            >
              {submitState.error}
            </p>
          )}


          {/* Submit button */}
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <p className="text-[9px] text-slate-500">
              Maximum 5 files · 5 MB per file
            </p>

            <button
              type="submit"
              disabled={
                submitState.loading
                || !replyMessage.trim()
              }
              className="rounded-xl bg-blue-600 px-4 py-2.5 text-[10px] font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitState.loading
                ? 'Submitting reply...'
                : 'Submit information'}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}


export default InformationExchange
