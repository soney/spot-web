# frozen_string_literal: true

# Drops records marked `draft: true` from every list-shaped _data file, so a
# record can live in the repo (reviewed, committed) without appearing anywhere
# on the built site: not on /research, /news, the homepage, the CV, a
# generated /papers/<id>/ page, the JSON-LD, or the MCP index.
#
#   - id: some_paper_2027
#     draft: true
#     title: ...
#
# It runs on :post_read, before any generator or template sees site.data, so
# every consumer gets the filtered lists and none of them needs to know about
# drafts. Delete the `draft:` line to publish.
#
# Preview drafts locally with Jekyll's own flag:
#   bundle exec jekyll serve --drafts      (or: npm run develop:drafts)
# which sets `show_drafts` in the site config and leaves every record in place.
#
# `draft` must be a bare boolean. A quoted "true" is also honoured (and warned
# about), so a quoting slip hides the record rather than publishing it.
module Drafts
  def self.draft?(record)
    return false unless record.is_a?(Hash) && record.key?("draft")

    value = record["draft"]
    return value if value == true || value == false

    Jekyll.logger.warn "Drafts:", "#{record["id"].inspect} has draft: #{value.inspect}; " \
                                  "use a bare `draft: true` -- treating it as a draft"
    true
  end
end

Jekyll::Hooks.register :site, :post_read do |site|
  next if site.config["show_drafts"]

  hidden = {}
  site.data.each do |key, records|
    next unless records.is_a?(Array)

    kept = records.reject { |record| Drafts.draft?(record) }
    next if kept.size == records.size

    hidden[key] = records.size - kept.size
    site.data[key] = kept
  end
  next if hidden.empty?

  # A published news item or cluster that points at a hidden paper renders
  # the paper's chip as nothing at all, silently, so say so here.
  live_pub_ids = Array(site.data["publications"]).map { |p| p["id"] }
  Array(site.data["news"]).each do |item|
    Array(item["relevant_publications"]).each do |id|
      next if live_pub_ids.include?(id)

      Jekyll.logger.warn "Drafts:", "news item #{item["date"].inspect} links #{id.inspect}, " \
                                    "which is a draft or does not exist"
    end
  end

  summary = hidden.map { |key, n| "#{n} #{key}" }.join(", ")
  Jekyll.logger.info "Drafts:", "hiding #{summary} (preview with --drafts)"
end
