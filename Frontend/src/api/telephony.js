// Phone numbers and multi-provider telephony. Everything is owner-scoped; secrets are sent once (connect) and never come back.
//
// Config: { provider, ready, checks, setup_checks, inbound_ready, providers, answer_url, hangup_url, stream_status_url, stream_ws_url }
// Connection: { id, provider, account_id, account_name|null, status: 'unverified'|'verified'|'failed', last_verified_at|null, last_error_code|null, last_error_message|null, created_at } | null
// Number: { id, e164, provider, routing_provider|null, country|null, number_type|null, ownership_type, connection_method|null,
//           forwarding_target_number_id|null, forwarding_target_e164|null, verified, verification_status, verification_expires_at|null,
//           verified_at|null, agent_id|null, agent_name|null, inbound_enabled, routing_applied, inbound_status: 'active'|'pending'|'off', created_at }
// Call: { id, number_id|null, number|null, provider|null, agent_id|null, agent_name|null, direction, from_number|null, status,
//         reject_reason|null, error_code|null, hangup_cause|null, started_at, ended_at|null, duration_seconds|null, conversation_id|null }

export const CALLS_PAGE_SIZE = 10

export function telephonyApi(client) {
  const number = (id) => `/telephony/numbers/${encodeURIComponent(id)}`
  return {
    config(options) {
      return client.get('/telephony/config', options)
    },
    connections(options) {
      return client.get('/telephony/connections', options)
    },
    connection(provider, options) {
      if (provider && typeof provider === 'object' && !options) {
        return client.get('/telephony/connection', provider)
      }
      return client.get('/telephony/connection', { ...options, query: provider ? { provider } : undefined })
    },
    connect({ provider = 'plivo', authId, accountId, authToken }, options) {
      const id = accountId ?? authId
      return client.post('/telephony/connection', { provider, auth_id: id, auth_token: authToken }, options)
    },
    verify(provider, options) {
      if (provider && typeof provider === 'object' && !options) {
        return client.post('/telephony/connection/verify', undefined, provider)
      }
      return client.post('/telephony/connection/verify', undefined, { ...options, query: provider ? { provider } : undefined })
    },
    disconnect(provider, options) {
      if (provider && typeof provider === 'object' && !options) {
        return client.delete('/telephony/connection', provider)
      }
      return client.delete('/telephony/connection', { ...options, query: provider ? { provider } : undefined })
    },
    numbers(options) {
      return client.get('/telephony/numbers', options)
    },
    sync(provider, options) {
      if (provider && typeof provider === 'object' && !options) {
        return client.post('/telephony/numbers/sync', undefined, provider)
      }
      return client.post('/telephony/numbers/sync', undefined, { ...options, query: provider ? { provider } : undefined })
    },
    search({ provider, countryIso, type, pattern }, options) {
      return client.get('/telephony/numbers/search', {
        ...options,
        query: { provider: provider || undefined, country_iso: countryIso, type: type || undefined, pattern: pattern || undefined },
      })
    },
    buy({ provider, number: phoneNumber, complianceApplicationId }, options) {
      return client.post(
        '/telephony/numbers/buy',
        { provider: provider || undefined, number: phoneNumber, confirm: true, compliance_application_id: complianceApplicationId || undefined },
        options,
      )
    },
    addOwnNumber({ countryCode, phoneNumber, connectionMethod, provider, forwardingTargetNumberId }, options) {
      return client.post(
        '/telephony/numbers/own',
        {
          country_code: countryCode,
          phone_number: phoneNumber,
          connection_method: connectionMethod,
          provider: provider || undefined,
          forwarding_target_number_id: forwardingTargetNumberId || undefined,
        },
        options,
      )
    },
    verifyNumber(id, options) {
      return client.post(`${number(id)}/verify`, undefined, options)
    },
    testRouting(id, options) {
      return client.post(`${number(id)}/test-routing`, undefined, options)
    },
    update(id, changes, options) {
      return client.patch(number(id), changes, options)
    },
    forget(id, options) {
      return client.delete(number(id), options)
    },
    calls({ numberId, status, limit = CALLS_PAGE_SIZE, offset = 0 } = {}, options) {
      return client.get('/telephony/calls', { ...options, query: { number_id: numberId || undefined, status: status || undefined, limit, offset } })
    },
  }
}
