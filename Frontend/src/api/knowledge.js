// Owner-scoped knowledge base (RAG). The server decides ownership; other users' sources and agents answer 404.
//
// Source: { id, kind: 'file'|'website', name, status: 'queued'|'processing'|'ready'|'failed', error_message|null,
//           url|null, filename|null, content_type|null, size_bytes|null, char_count, chunk_count, created_at,
//           updated_at, processed_at|null, agent_ids: [agentId] }
// SourceDetail adds `preview` (the first part of the extracted text).
// Uploads and website adds answer 202 with the new source in `queued`; poll list() until it is ready or failed.
// search -> { searched_sources, results: [{ chunk_id, source_id, source_name, chunk_index, content, score }] }

export function knowledgeApi(client) {
  const source = (id) => `/knowledge/sources/${encodeURIComponent(id)}`
  const attach = (agentId, sourceId) => `/agents/${encodeURIComponent(agentId)}/knowledge/${encodeURIComponent(sourceId)}`
  return {
    status(options) {
      return client.get('/knowledge/status', options)
    },
    list({ limit = 200, offset = 0, agentId, q } = {}, options) {
      return client.get('/knowledge/sources', { ...options, query: { limit, offset, agent_id: agentId, q } })
    },
    get(id, options) {
      return client.get(source(id), options)
    },
    chunks(id, { limit = 20, offset = 0 } = {}, options) {
      return client.get(`${source(id)}/chunks`, { ...options, query: { limit, offset } })
    },
    upload(file, { agentId } = {}, options) {
      const form = new FormData()
      form.append('file', file, file.name)
      if (agentId) form.append('agent_id', agentId)
      return client.post('/knowledge/sources/upload', form, options)
    },
    addWebsite({ url, name, agentId }, options) {
      const body = { url }
      if (name) body.name = name
      if (agentId) body.agent_id = agentId
      return client.post('/knowledge/sources/website', body, options)
    },
    reprocess(id, options) {
      return client.post(`${source(id)}/reprocess`, undefined, options)
    },
    remove(id, options) {
      return client.delete(source(id), options)
    },
    search({ query, agentId, topK }, options) {
      const body = { query }
      if (agentId) body.agent_id = agentId
      if (topK) body.top_k = topK
      return client.post('/knowledge/search', body, options)
    },
    attach(agentId, sourceId, options) {
      return client.put(attach(agentId, sourceId), undefined, options)
    },
    detach(agentId, sourceId, options) {
      return client.delete(attach(agentId, sourceId), options)
    },
  }
}
