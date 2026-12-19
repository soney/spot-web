source "https://rubygems.org"

gem "jekyll", "~> 4.4"

# Liquid 4 requires bigdecimal, which stopped being a default gem in Ruby 3.4.
# It used to arrive transitively through google-protobuf; list it directly so
# the build does not depend on that (CI runs the Ruby in .ruby-version).
gem "bigdecimal"

group :jekyll_plugins do
  gem "jekyll-feed", "~> 0.18"
  gem "jekyll-sitemap", "~> 1.4"
end
