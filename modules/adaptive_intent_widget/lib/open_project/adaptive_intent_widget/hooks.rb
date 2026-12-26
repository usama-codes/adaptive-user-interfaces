# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

module OpenProject::AdaptiveIntentWidget
  class Hooks < ::OpenProject::Hook::ViewListener
    render_on :view_layouts_base_top_menu,
              partial: "hooks/adaptive_intent_widget/assistant_button"
    render_on :view_layouts_base_body_bottom,
              partial: "hooks/adaptive_intent_widget/widget"
  end
end
