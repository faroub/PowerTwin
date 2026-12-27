import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { IonicModule } from "@ionic/angular";
import { TranslatePipe } from "@ngx-translate/core";
import { OfflineComponent } from "./offline.component";

@NgModule({
    imports: [CommonModule, IonicModule, TranslatePipe],
    declarations: [OfflineComponent],
    exports: [OfflineComponent],
})
export class EdgeOfflineModule {}
