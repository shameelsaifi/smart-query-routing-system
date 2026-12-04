
import { apiRequest } from './apiClient'


export function createTicket(
  accessToken,
  payload,
) {
  return apiRequest(
    '/tickets',
    {
      method: 'POST',
      accessToken,
      body: payload,
      errorMessage: (
        'Query submission failed. Please try again.'
      ),
    },
  )
}


export async function getStudentTickets(
  accessToken,
  filters = {},
  signal,
) {
  const query =
    new URLSearchParams({
      page: String(
        filters.page ?? 1,
      ),

      page_size: String(
        filters.pageSize ?? 10,
      ),
    })


  if (
    filters.search?.trim()
  ) {
    query.set(
      'search',
      filters.search.trim(),
    )
  }


  if (
    filters.status
  ) {
    query.set(
      'status',
      filters.status,
    )
  }


  if (
    filters.source
  ) {
    query.set(
      'source',
      filters.source,
    )
  }


  const data =
    await apiRequest(
      `/tickets?${query}`,
      {
        accessToken,
        signal,

        errorMessage: (
          'Ticket history could not be loaded. '
          + 'Please try again.'
        ),
      },
    )


  if (
    !Array.isArray(
      data?.items,
    )
    || !Number.isInteger(
      data.total,
    )
    || !Number.isInteger(
      data.page,
    )
    || !Number.isInteger(
      data.total_pages,
    )
  ) {
    throw new Error(
      'Ticket history returned an unexpected response.',
    )
  }


  return data
}


export async function getStudentTicketDetails(
  accessToken,
  ticketNumber,
  {
    beforeSequence = null,
    signal,
  } = {},
) {
  if (
    signal?.aborted
  ) {
    throw new DOMException(
      'Request cancelled.',
      'AbortError',
    )
  }


  const controller =
    new AbortController()


  const cancel =
    () => {
      controller.abort()
    }


  signal?.addEventListener(
    'abort',
    cancel,
    {
      once: true,
    },
  )


  const timeout =
    window.setTimeout(
      () =>
        controller.abort(),
      15000,
    )


  const query =
    new URLSearchParams()


  if (
    beforeSequence !== null
  ) {
    query.set(
      'before_sequence',
      beforeSequence,
    )
  }


  const suffix =
    query.size
      ? `?${query}`
      : ''


  try {
    const data =
      await apiRequest(
        `/tickets/${encodeURIComponent(ticketNumber)}${suffix}`,
        {
          accessToken,

          signal:
            controller.signal,

          cache:
            'no-store',

          errorMessage: (
            'Ticket details could not be loaded. '
            + 'Please try again.'
          ),
        },
      )


    if (
      data?.ticket
        ?.ticket_number
        !== ticketNumber
      || !Array.isArray(
        data?.history,
      )
      || (
        data.next_before_sequence
          !== null
        && (
          typeof (
            data.next_before_sequence
          ) !== 'string'
          || !/^[1-9]\d*$/.test(
            data.next_before_sequence,
          )
        )
      )
    ) {
      throw new Error(
        'Ticket details returned an unexpected response.',
      )
    }


    return data

  } catch (error) {
    if (
      controller.signal.aborted
      && !signal?.aborted
    ) {
      throw new Error(
        'Ticket request timed out. Please retry.',
        {
          cause: error,
        },
      )
    }


    throw error

  } finally {
    window.clearTimeout(
      timeout,
    )


    signal?.removeEventListener(
      'abort',
      cancel,
    )
  }
}


export async function getAssignedTickets(
  accessToken,
  signal,
) {
  const data =
    await apiRequest(
      '/tickets/assigned-to-me',
      {
        accessToken,
        signal,

        errorMessage: (
          'Assigned tickets could not be loaded.'
        ),
      },
    )


  return Array.isArray(
    data,
  )
    ? data
    : data?.tickets || []
}


export function startTicket(
  accessToken,
  ticketNumber,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/start`,
    {
      method: 'PATCH',

      accessToken,

      errorMessage: (
        'Ticket status could not be updated.'
      ),
    },
  )
}


export function resolveTicket(
  accessToken,
  ticketNumber,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/resolve`,
    {
      method: 'PATCH',

      accessToken,

      errorMessage: (
        'Ticket could not be resolved.'
      ),
    },
  )
}


export function getTicketResponse(
  accessToken,
  ticketNumber,
  signal,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/response`,
    {
      accessToken,
      signal,

      cache: 'no-store',

      errorMessage: (
        'Response workspace could not be loaded.'
      ),
    },
  )
}


export function saveTicketResponse(
  accessToken,
  ticketNumber,
  payload,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/response`,
    {
      method: 'PUT',

      accessToken,
      body: payload,

      errorMessage: (
        'Response draft could not be saved.'
      ),
    },
  )
}


export function approveTicketResponse(
  accessToken,
  ticketNumber,
  payload,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/response/approve`,
    {
      method: 'POST',

      accessToken,
      body: payload,

      errorMessage: (
        'Response could not be approved.'
      ),
    },
  )
}


export function queueResponseDelivery(
  accessToken,
  responseId,
) {
  return apiRequest(
    `/email-delivery/responses/${encodeURIComponent(responseId)}/queue`,
    {
      method: 'POST',

      accessToken,

      errorMessage: (
        'Email could not be queued for delivery.'
      ),
    },
  )
}


export function createInformationRequest(
  accessToken,
  ticketNumber,
  message,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/information-request`,
    {
      method: 'POST',

      accessToken,

      body: {
        message,
      },

      errorMessage: (
        'Information request could not be created.'
      ),
    },
  )
}


export function getInformationExchange(
  accessToken,
  ticketNumber,
  signal,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/information-exchange`,
    {
      accessToken,
      signal,

      cache: 'no-store',

      errorMessage: (
        'Information exchange could not be loaded.'
      ),
    },
  )
}


/*
 * Student submits the requested information.
 * Attachments are sent as multipart/form-data.
 */
export function submitInformationReply(
  accessToken,
  ticketNumber,
  message,
  attachments = [],
) {
  const formData =
    new FormData()


  formData.append(
    'message',
    message,
  )


  for (
    const file of Array.from(attachments)
  ) {
    formData.append(
      'attachments',
      file,
      file.name,
    )
  }


  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/information-reply`,
    {
      method: 'POST',

      accessToken,
      body: formData,

      errorMessage: (
        'Your information could not be submitted. '
        + 'Please try again.'
      ),
    },
  )
}


/*
 * Downloads an attachment submitted with a student reply.
 * Returns a Blob.
 */
export function downloadInformationReplyAttachment(
  accessToken,
  ticketNumber,
  attachmentId,
  signal,
) {
  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/information-reply/attachments/${encodeURIComponent(attachmentId)}/download`,
    {
      accessToken,
      signal,

      responseType: 'blob',

      errorMessage: (
        'Attachment could not be downloaded. '
        + 'Please try again.'
      ),
    },
  )
}


export function getHodDashboard(
  accessToken,
  signal,
) {
  return apiRequest(
    '/tickets/hod/dashboard',
    {
      accessToken,
      signal,

      errorMessage: (
        'HOD dashboard could not be loaded.'
      ),
    },
  )
}


/*
 * Loads the complete ticket review information for HOD.
 *
 * Includes:
 * - Original student query
 * - Student details
 * - Original query attachments
 * - Information requests and student replies
 * - Student reply attachments
 * - Status history
 * - Escalation history
 * - Final response
 *
 * This uses the dedicated HOD endpoint.
 * It does not use the Student ticket-detail endpoint.
 */
export async function getHodTicketDetails(
  accessToken,
  ticketNumber,
  signal,
) {
  const data =
    await apiRequest(
      `/tickets/${encodeURIComponent(ticketNumber)}/hod-details`,
      {
        accessToken,
        signal,

        cache: 'no-store',

        errorMessage: (
          'HOD ticket details could not be loaded. '
          + 'Please try again.'
        ),
      },
    )


  if (
    data?.ticket?.ticket_number
      !== ticketNumber
  ) {
    throw new Error(
      'HOD ticket details returned an unexpected response.',
    )
  }


  return data
}


/*
 * Downloads an attachment from the HOD ticket review.
 *
 * attachmentType must be:
 * - QUERY
 * - INFORMATION_REPLY
 *
 * Returns a Blob.
 */
export function downloadHodTicketAttachment(
  accessToken,
  ticketNumber,
  attachmentId,
  attachmentType,
  signal,
) {
  if (
    ![
      'QUERY',
      'INFORMATION_REPLY',
    ].includes(attachmentType)
  ) {
    throw new Error(
      'Invalid HOD attachment type.',
    )
  }


  const query =
    new URLSearchParams({
      attachment_type: attachmentType,
    })


  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/hod-attachments/${encodeURIComponent(attachmentId)}/download?${query}`,
    {
      accessToken,
      signal,

      cache: 'no-store',

      responseType: 'blob',

      errorMessage: (
        'HOD attachment could not be downloaded. '
        + 'Please try again.'
      ),
    },
  )
}


export function performHodAction(
  accessToken,
  ticketNumber,
  action,
  newOfficerId = null,
) {
  const query =
    new URLSearchParams({
      action,
    })


  if (
    newOfficerId
  ) {
    query.set(
      'new_officer_id',
      newOfficerId,
    )
  }


  return apiRequest(
    `/tickets/${encodeURIComponent(ticketNumber)}/hod-action?${query}`,
    {
      method: 'PATCH',

      accessToken,

      errorMessage: (
        'HOD action could not be completed.'
      ),
    },
  )
}
