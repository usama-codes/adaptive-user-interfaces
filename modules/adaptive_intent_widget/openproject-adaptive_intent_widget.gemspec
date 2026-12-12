# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

Gem::Specification.new do |s|
  s.name = "openproject-adaptive_intent_widget"
  s.version = "1.0.0"
  s.authors = "Adaptive UI Team"
  s.summary = "Adaptive intent chat widget for OpenProject"
  s.description = "Embeds the Adaptive UI intent chat widget in OpenProject."
  s.license = "GPL-3.0-only"
  s.files = Dir["{app,config,lib}/**/*"] + %w(README.md)
  s.metadata["rubygems_mfa_required"] = "true"
end
