# frozen_string_literal: true

module OpenProject::AdaptiveIntentWidget
  class Hooks < ::OpenProject::Hook::ViewListener
    render_on :view_layouts_base_body_bottom,
              partial: "hooks/adaptive_intent_widget/widget"
  end
end
