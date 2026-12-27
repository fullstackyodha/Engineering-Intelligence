import { Component, input } from '@angular/core';

@Component({
  selector: 'ei-notice-banner',
  standalone: true,
  templateUrl: './notice-banner.component.html',
  styleUrl: './notice-banner.component.css',
})
export class NoticeBannerComponent {
  readonly error = input('');
  readonly notice = input('');
}
