# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

module AdaptiveIntentWidget
  class AssistantController < ApplicationController
    before_action :require_login
    before_action :require_assistant

    no_authorization_required! :show

    layout "global"

    def show; end

    private

    def require_assistant
      render_404 unless OpenProject::AdaptiveIntentWidget.assistant_shown?
    end
  end
end
