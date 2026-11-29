# Adaptive Intent Widget — Environment Notes

## OpenProject Integration

The Adaptive Intent Widget is integrated into OpenProject through a local Rails plugin:

`modules/adaptive_intent_widget`

The plugin is registered in `Gemfile.modules`:

```ruby
gem 'openproject-adaptive_intent_widget', path: 'modules/adaptive_intent_widget'
```


## Global Widget Injection

The widget is injected globally using OpenProject's view hook:

`view_layouts_base_body_bottom`

Implementation:

- Hook class: `OpenProject::AdaptiveIntentWidget::Hooks`
- Hook file: `modules/adaptive_intent_widget/lib/open_project/adaptive_intent_widget/hooks.rb`
- View partial: `modules/adaptive_intent_widget/app/views/hooks/adaptive_intent_widget/_widget.html.erb`

The hook renders the partial at the bottom of the base layout, making the widget available across OpenProject pages.

## Frontend Assets

The standalone widget assets are stored in the repository's `widget/` directory:

- `widget/adaptive-intent-widget.js`
- `widget/adaptive-intent-widget.css`

The Rails engine adds this directory to the Sprockets asset paths and precompiles both assets.

The partial includes:

- `stylesheet_link_tag` for the widget stylesheet.
- `nonced_javascript_include_tag` for the widget JavaScript.

## BFF Configuration

Configure the BFF base URL using the environment variable:

`ADAPTIVE_UI_BFF_URL`

Example: `export ADAPTIVE_UI_BFF_URL=http://localhost:8000`

If the variable is not set, the widget currently defaults to `http://localhost:8000`.

The URL is passed to the widget through the root element's `data-bff-base-url` attribute.

## Current Integration Status

The following have been implemented and verified:

- Rails plugin loads successfully.
- Widget hook is registered with OpenProject.
- The body-bottom hook includes the widget listener.
- The widget partial renders successfully.
- Both JavaScript and CSS assets resolve through Sprockets.
- The frontend helper methods are available in Rails views.
- The widget reads its configurable BFF base URL from `data-bff-base-url`.
- On page load, the widget sends `POST /session` to the BFF.
- The returned `session_id` is retained in JavaScript memory only.
- The browser successfully created a session and received HTTP `201 Created`.
- The BFF CORS preflight for the OpenProject origin was verified successfully.
- The widget JavaScript asset served by OpenProject contains the session initialization code.

The widget currently provides its standalone chat interface and local message rendering. Sending intent requests to `/intent`, displaying intent responses, and retry handling are outside this integration step and remain for T2.8.

## BFF CORS Configuration

The BFF allows browser requests from the configured OpenProject origin.

Configure the origin using:

`OPENPROJECT_ORIGIN`

Default development value:

`http://localhost:3000`

The value must match the OpenProject browser origin exactly, including the scheme and port. For deployments using a different host, port, or HTTPS, update this environment variable accordingly.

The CORS middleware currently permits:

- Methods: GET, POST, OPTIONS
- Headers: Content-Type, Authorization
- Origins: only the configured OpenProject origin

Wildcard origins and credentialed cross-origin requests are not enabled.

## OpenProject Content Security Policy (CSP)

The OpenProject CSP allows the widget's configured BFF URL under the
`connect-src` directive.

Configure the BFF URL using:

`ADAPTIVE_UI_BFF_URL`

Default development value:

`http://localhost:8000`

The CSP initializer extracts the origin (scheme, host, and non-default
port) from this URL and adds it to `connect-src`. Only HTTP and HTTPS
URLs with a host are accepted.

The configuration is implemented in:

`config/initializers/content_security_policy.rb`

After changing `ADAPTIVE_UI_BFF_URL`, restart OpenProject so the updated
CSP is applied.

Verified: the HTTP response from `/login` includes
`http://localhost:8000` in its `connect-src` directive.
