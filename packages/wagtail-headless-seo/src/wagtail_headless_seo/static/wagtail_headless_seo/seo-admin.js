/*
 * Character counters and live search / social previews for wagtail-headless-seo.
 * Registers two Stimulus controllers on Wagtail's own application, so there is no
 * build step and no dependency beyond what the Wagtail admin already loads.
 */
(() => {
  const app = window.wagtail && window.wagtail.app;
  const Controller = window.StimulusModule && window.StimulusModule.Controller;
  if (!app || !Controller) return;

  // Count what people see as characters: "é" or a Bengali conjunct counts once.
  const segmenter = window.Intl && Intl.Segmenter ? new Intl.Segmenter() : null;
  const length = (text) =>
    segmenter ? [...segmenter.segment(text)].length : [...text].length;

  const fill = (template, values) =>
    template.replace(/\{(\w+)\}/g, (match, key) =>
      key in values ? values[key] : match,
    );

  class CountController extends Controller {
    static targets = ['input', 'output'];

    static values = { max: Number, label: String, overLabel: String };

    connect() {
      this.update();
    }

    update() {
      const count = length(this.inputTarget.value);
      const over = count > this.maxValue;
      this.outputTarget.textContent = fill(
        over ? this.overLabelValue : this.labelValue,
        { count, max: this.maxValue },
      );
      this.outputTarget.classList.toggle(
        'headless-seo-count__output--over',
        over,
      );
    }
  }

  class PreviewController extends Controller {
    static targets = [
      'title',
      'url',
      'description',
      'socialTitle',
      'socialDescription',
      'image',
    ];

    static values = {
      fields: Object,
      origin: String,
      parentPath: String,
      home: Boolean,
      siteName: String,
      titleTemplate: String,
      fallbackDescription: String,
      fallbackImage: String,
    };

    connect() {
      this.update = this.update.bind(this);
      this.inputs = {};
      Object.entries(this.fieldsValue).forEach(([key, id]) => {
        const input = document.getElementById(id);
        if (!input) return;
        this.inputs[key] = input;
        input.addEventListener('input', this.update);
        input.addEventListener('change', this.update);
      });
      // The image chooser swaps its preview <img> and toggles a "blank" class
      // without always firing an input event, so watch it directly.
      const chooser =
        this.inputs.socialImage &&
        document.getElementById(`${this.inputs.socialImage.id}-chooser`);
      if (chooser && this.hasImageTarget) {
        this.observer = new MutationObserver(this.update);
        this.observer.observe(chooser, {
          attributes: true,
          attributeFilter: ['class', 'src'],
          subtree: true,
        });
      }
      this.update();
    }

    disconnect() {
      Object.values(this.inputs).forEach((input) => {
        input.removeEventListener('input', this.update);
        input.removeEventListener('change', this.update);
      });
      if (this.observer) this.observer.disconnect();
    }

    value(key) {
      const input = this.inputs[key];
      return input ? input.value.trim() : '';
    }

    update() {
      const seoTitle = this.value('seoTitle');
      const description =
        this.value('searchDescription') || this.fallbackDescriptionValue;

      if (this.hasTitleTarget) {
        this.titleTarget.textContent =
          seoTitle ||
          fill(this.titleTemplateValue, {
            page_title: this.value('title'),
            site_name: this.siteNameValue,
          }).trim();
      }
      if (this.hasDescriptionTarget) {
        this.descriptionTarget.textContent = description;
      }
      if (this.hasUrlTarget) {
        const slug = this.value('slug');
        const path = this.homeValue
          ? '/'
          : `${this.parentPathValue}${slug ? `${slug}/` : ''}`;
        const host = this.originValue.replace(/^https?:\/\//, '');
        this.urlTarget.textContent = [host, ...path.split('/').filter(Boolean)]
          .join(' › ');
      }
      if (this.hasSocialTitleTarget) {
        this.socialTitleTarget.textContent =
          this.value('socialTitle') || seoTitle || this.value('title');
      }
      if (this.hasSocialDescriptionTarget) {
        this.socialDescriptionTarget.textContent =
          this.value('socialDescription') || description;
      }
      if (this.hasImageTarget) this.updateImage();
    }

    // The chooser's current thumbnail: '' when cleared, null without a chooser.
    chosenThumbnail() {
      const input = this.inputs.socialImage;
      const chooser = input && document.getElementById(`${input.id}-chooser`);
      if (!chooser) return null;
      if (chooser.classList.contains('blank')) return '';
      const image = chooser.querySelector('[data-chooser-image]');
      return (image && image.getAttribute('src')) || '';
    }

    updateImage() {
      // The server rendered the full-size image; only replace it (with the
      // chooser's thumbnail) once the editor picks or clears an image.
      const chosen = this.chosenThumbnail();
      if (chosen === null) return;
      if (this.lastChosen === undefined) this.lastChosen = chosen;
      if (chosen === this.lastChosen) return;
      this.lastChosen = chosen;
      const src = chosen || this.fallbackImageValue;
      if (src) this.imageTarget.src = src;
      this.imageTarget.hidden = !src;
    }
  }

  app.register('headless-seo-count', CountController);
  app.register('headless-seo-preview', PreviewController);
})();
