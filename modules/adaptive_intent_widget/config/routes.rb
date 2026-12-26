# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

Rails.application.routes.draw do
  get "/my/assistant", to: "adaptive_intent_widget/assistant#show", as: :my_assistant
end
